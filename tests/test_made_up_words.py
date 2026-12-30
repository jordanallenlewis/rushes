"""Check likely inventions over noise while preserving uncertain speech (#1024, #1238).
Made-up sound and words, and the sample take's own voice."""

import importlib.machinery
import json
import re
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import loud_moments, voice_activity
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines import asr
from rushes.stages import transcribe as T
from rushes.stages.captions import captions
from rushes.stages.cut import build_edl
from rushes.stages.package import package
from rushes.stages.plan import plan
from rushes.storyboard import board, propose, read
from rushes.voice_activity import Ear, in_no_time, over_and_over, speech_spans, spoken

from .storyboard_look import profile, row, shot
from .test_loud_moments import _noise, _swell
from .test_plan_package_text import _ctx

RATE = 16000
SAID = [
    *(("Three", 1.0, 1.4), ("bridges", 1.5, 1.9), ("were", 2.0, 2.2), ("closed.", 2.3, 2.9)),
    *(("Nobody", 5.0, 5.4), ("could", 5.5, 5.7), ("say", 5.8, 6.0), ("why.", 6.1, 6.6)),
    *(("Now", 40.0, 40.3), ("the", 40.4, 40.5), ("harbour", 40.6, 41.0), ("is", 41.1, 41.2), ("open.", 41.3, 41.9)),
]
ROAR = (12.0, 36.0)
# As a real recogniser wrote them over an engine: a line at an ordinary pace, one in no time at all, one over and over.
INVENTED = [
    *((w, 14.0 + 0.4 * k, 14.3 + 0.4 * k) for k, w in enumerate("So uh we use the data from the satellite.".split())),
    *((w, 22.0 + 0.02 * k, 22.02 + 0.02 * k) for k, w in enumerate("Use the data that we use for the data here.".split())),
    *((w, 26.0 + 0.4 * k, 26.3 + 0.4 * k) for k, w in enumerate([*["the", "data"] * 6, "data."])),
]


def _rows(spec, **more):
    return [{"w": w, "t0": round(a, 3), "t1": round(b, 3), **more} for w, a, b in spec]


def _sound(path, y):
    sf.write(path, y, RATE, subtype="PCM_16")
    return path


# ------------------------------------------------------------------------------------------------ what makes a line go
LINE = [("We", 5.0, 5.3), ("measured", 5.4, 5.8), ("it", 5.9, 6.0), ("last", 6.1, 6.4), ("spring.", 6.5, 7.0)]
AT_ONCE = [(w, 5.0 + 0.02 * k, 5.02 + 0.02 * k) for k, (w, _, _) in enumerate(LINE)]
AGAIN = [(w, 5.0 + 0.4 * k, 5.3 + 0.4 * k) for k, w in enumerate(["the", "data"] * 5)]


def _around(level, even=False):
    """A voice from 1 to 3 s at 0.05, and something at ``level`` from 4.5 to 9.5 s that goes up and down like speech."""
    t = np.arange(10 * RATE) / RATE
    noise = np.random.default_rng(2).standard_normal(len(t))
    y = 0.05 * np.sin(2 * np.pi * 150 * t) * ((t > 1) & (t < 3))
    sway = 1.0 if even else 0.1 + np.sin(2 * np.pi * 2 * t) ** 2
    return y + level * noise * sway * ((t > 4.5) & (t < 9.5))


@pytest.mark.parametrize(
    ("line", "level", "more", "stays"),
    [
        (LINE, 0.005, {}, True),  # quieter than the voice and alive: somebody far away, whom only the recogniser hears
        (LINE, 0.4, {}, False),  # a roar
        (LINE, 0.0, {}, False),  # no sound at all
        (AT_ONCE, 0.005, {}, False),  # nobody says five words in a tenth of a second
        (AGAIN, 0.005, {}, False),
        (LINE, 0.005, {"aligned": False}, False),  # the aligner looked for the letters and found none
        (LINE, 0.4, {"aligned": True}, True),
    ],
    ids=["far away", "loud", "nothing", "no time", "again and again", "not aligned", "aligned"],
)
def test_a_line_goes_only_for_a_second_reason(tmp_path, monkeypatch, line, level, more, stays):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    words = _rows([("One.", 1.0, 3.0)]) + _rows(line, **more)
    ear = Ear(_sound(tmp_path / "a.wav", _around(level)), [(1.0, 3.0)])
    assert ear.spoken(words) == (words if stays else words[:1])
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 1.0)
    assert ear.spoken(words) == words  # a voice is heard at a usual level: nothing else is asked


def test_an_empty_room_says_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    words = _rows([("One.", 1.0, 3.0), *LINE])
    assert len(Ear(_sound(tmp_path / "a.wav", _around(0.001, even=True)), [(1.0, 3.0)]).spoken(words)) == 1


def test_where_nobody_is_heard_at_all_no_line_stays(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    assert Ear(_sound(tmp_path / "a.wav", _around(0.005)), []).spoken(_rows(LINE)) == []


def test_a_click_that_sounds_like_a_voice_saves_no_line_said_in_no_time(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.2)
    spans = [(1.0, 3.0), (5.02, 5.15)]
    words = _rows([("One.", 1.0, 3.0), *AT_ONCE])
    assert len(Ear(_sound(tmp_path / "a.wav", _around(0.4)), spans).spoken(words)) == 1
    assert len(Ear(tmp_path / "a.wav", [(1.0, 3.0), (4.8, 6.0)]).spoken(words)) == 6  # said, only badly timed


def test_an_invented_line_after_one_with_letters_goes_only_over_a_roar(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    more = _rows([("Use", 7.6, 7.8), ("the", 7.9, 8.0), ("data", 8.1, 8.4), ("here.", 8.5, 8.8)], aligned=False)
    words = _rows([("One.", 1.0, 3.0)]) + _rows(LINE, aligned=True) + more
    assert Ear(_sound(tmp_path / "a.wav", _around(0.4)), [(1.0, 3.0)]).spoken(words) == words[:6]
    assert Ear(_sound(tmp_path / "b.wav", _around(0.005)), [(1.0, 3.0)]).spoken(words) == words


def test_a_line_in_no_time_does_not_borrow_the_voice_of_the_sentence_beside_it(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    said = _rows([("One", 1.0, 1.6), ("two", 1.7, 2.3), ("three.", 2.4, 3.0)])
    invented = _rows([(w, 3.3 + 0.02 * k, 3.32 + 0.02 * k) for k, (w, _, _) in enumerate(LINE)])
    assert Ear(_sound(tmp_path / "a.wav", _around(0.4)), [(1.0, 3.0)]).spoken(said + invented) == said


def test_a_real_sentence_written_into_one_instant_beside_its_voice_stays(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.0)
    late = _rows([(w, 3.1 + 0.02 * k, 3.12 + 0.02 * k) for k, (w, _, _) in enumerate(LINE)])  # said from 1 to 3 s
    assert Ear(_sound(tmp_path / "a.wav", _around(0.4)), [(1.0, 3.0)]).spoken(late) == late


def test_one_line_that_is_heard_does_not_save_the_next(tmp_path, monkeypatch):
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 1.0 if a > 7.5 else 0.0)
    words = _rows([("One.", 1.0, 3.0), *LINE, ("We", 8.0, 8.2), ("met", 8.3, 8.6), ("there.", 8.7, 9.1)])
    said = Ear(_sound(tmp_path / "a.wav", _around(0.4)), [(1.0, 3.0)]).spoken(words)
    assert " ".join(w["w"] for w in said) == "One. We met there."


def test_ordinary_repeats_and_short_words_are_no_sign():
    said = lambda text: _rows([(w, 0.3 * k, 0.3 * k + 0.2) for k, w in enumerate(text.split())])  # noqa: E731
    assert not over_and_over(said("No, no, no, no."))
    assert not over_and_over(said("We go up and we go down and we go home again."))
    assert over_and_over(said("the data, the data, the data, the data, the data,"))
    assert not in_no_time(said("I am a man of few words."))


# ------------------------------------------------------------------------------------------------ real speech
def _voices():
    """The sample take's voice as it is, and as a deeper and a higher one that speak slower and faster."""
    from scipy.signal import resample_poly

    root = Path(__file__).parents[1] / "examples" / "sample-take"
    import subprocess

    cmd = ["ffmpeg", "-v", "error", "-i", str(root / "take.mp4"), "-ar", str(RATE), "-ac", "1", "-f", "f32le", "-"]
    x = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)
    words = json.loads((root / "transcript.json").read_text(encoding="utf-8"))["words"]
    for name, up, down in (("as recorded", 1, 1), ("deeper", 7, 6), ("higher", 5, 6)):
        k = up / down
        yield name, resample_poly(x, up, down), [{"w": w["w"], "t0": w["t0"] * k, "t1": w["t1"] * k} for w in words]


def test_ordinary_speech_in_the_sample_take_is_no_loud_moment():
    _, y, words = next(_voices())
    assert loud_moments.find(y, RATE, words[11:17] + [words[49]]) == []


def _far(x):
    """The voice from across a hard room: mostly echo, no treble, and very quiet."""
    from scipy.signal import butter, fftconvolve, sosfilt

    n = int(0.8 * RATE)
    echo = np.random.default_rng(7).standard_normal(n) * np.exp(-np.arange(n) / RATE / 0.18)
    echo = 1.2 * echo / np.sqrt(np.sum(echo**2))
    echo[0] = 0.35
    return 0.03 * sosfilt(butter(2, 3500, fs=RATE, output="sos"), fftconvolve(x, echo)[: len(x)])


def test_a_quiet_or_far_voice_keeps_every_word(tmp_path):
    pytest.importorskip("faster_whisper")
    lost_before = 0
    for name, x, words in _voices():
        fan = np.convolve(np.random.default_rng(3).standard_normal(len(x)), np.ones(6) / 6, "same")
        loud = float(np.sqrt(np.mean(x[np.abs(x) > 0.05] ** 2)))
        for how, y in {
            "50 dB quieter": x * 10 ** (-50 / 20),
            "far away": _far(x),
            "beside a fan as loud as the voice": x + fan * loud / fan.std(),
        }.items():
            wav = _sound(tmp_path / "a.wav", y / max(1.0, float(np.abs(y).max())))
            spans = speech_spans(wav)
            lost_before += len(words) - len(spoken(words, spans))
            assert Ear(wav, spans).spoken(words) == words, (name, how)
    assert lost_before > 100  # by the detector alone these were taken for made-up words


def test_the_detector_does_not_take_a_machine_for_a_voice(tmp_path):
    pytest.importorskip("faster_whisper")
    t = np.arange(20 * RATE) / RATE
    noise = np.random.default_rng(5).standard_normal(len(t))
    engine = np.convolve(noise, np.ones(40) / 40, "same") + 0.1 * sum(np.sin(2 * np.pi * f * t) for f in (55, 110, 165))
    for y in (0.3 * noise, engine, 0.3 * noise * (0.3 + np.abs(np.sin(t)))):
        for level in (1.0, 0.01):
            wav = _sound(tmp_path / "a.wav", level * y / np.abs(y).max())
            assert Ear(wav, []).heard(5.0, 15.0) < voice_activity.LOOK_S


# ------------------------------------------------------------------------------------------------ the whole edit
@pytest.fixture
def take(tmp_path, monkeypatch):
    """A take with speech, 24 s of roar and speech again, and a recogniser that writes ``INVENTED`` over the roar. The
    detector takes a crack in the roar for a voice."""
    ctx = _ctx(tmp_path, **{"package.llm": False, "plan.llm": False, "cut.loud_max_s": 8.0, "graphics.enabled": False})
    y = _noise([ROAR], 44.0, [(a, b) for _, a, b in SAID])
    spans = [(1.0, 2.9), (5.0, 6.6), (22.1, 22.3), (40.0, 41.9)]
    sf.write(ctx.take / "a.wav", y, RATE)
    sf.write(ctx.w("voice.wav"), y, RATE)
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(ctx.take / "a.wav"), "duration": 44.0, "width": 1280,
                                                    "height": 720, "fps": 30.0})  # fmt: skip

    class Fake:
        def run(self, req, ctx):
            return asr.AsrRes(sorted(_rows([*SAID, *INVENTED]), key=lambda w: w["t0"]), "en", version="1")

    installed = types.ModuleType("faster_whisper")  # not in every install; ``Ear`` then hears nobody a second time either
    installed.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", installed)
    monkeypatch.setattr(voice_activity, "has_detector", lambda: True)
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: Fake(), raising=False)
    monkeypatch.setattr(T, "asr_engine", lambda ctx, sidecar=True: "faster-whisper")
    monkeypatch.setattr(T, "align_mode", lambda ctx, engine, exact=False: ("none", "not in this test"))
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    for name in ("rushes.voice_activity", "rushes.stages.cut", "rushes.transcript_fit"):
        monkeypatch.setattr(f"{name}.speech_spans", lambda wav: spans)
    monkeypatch.setattr("rushes.stages.cut.black_picture", lambda *a: [])
    return ctx


@pytest.fixture
def roar_at(take):
    """The take with its roar at another level against the voice (dB)."""

    def change(db):
        y, _ = sf.read(take.w("voice.wav"), dtype="float32")
        a, b = (round(t * RATE) for t in ROAR)
        voice = np.sqrt(np.mean(y[RATE : round(2.9 * RATE)] ** 2))
        y[a:b] *= voice * 10 ** (db / 20) / np.sqrt(np.mean(y[a:b] ** 2))
        for path in (take.w("voice.wav"), take.take / "a.wav"):
            sf.write(path, y, RATE)
        return take

    return change


@pytest.mark.parametrize("db", [2.0, 3.0, 10.0])
def test_none_stay_over_sound_a_little_louder_than_the_voice(roar_at, db):
    edl = _edit(roar_at(db))
    assert all(p["src1"] < ROAR[0] or p["src0"] > ROAR[1] for p in edl["pieces"] if p["sids"])


def _edit(ctx):
    T.transcribe(ctx.for_stage("transcribe"))
    plan(ctx.for_stage("plan"))
    return build_edl(ctx.for_stage("cut"))


@pytest.mark.parametrize("reply", ["Yes.", "Go!", "¡Sí!", "はい。", "Oops,"])
def test_a_brief_reply_after_a_pause_stays(tmp_path, monkeypatch, reply):
    quiet = reply in {"Yes.", "Oops,"}
    words = _rows([("Ready", 1, 3), (reply, 5, 5.18), ("Next.", 7, 9)])
    if quiet:
        words[1]["aligned"] = False
    monkeypatch.setattr(Ear, "heard", lambda self, a, b: 0.192)
    wav = _sound(tmp_path / "reply.wav", _around(0.005 if quiet else 0.4))
    assert Ear(wav, [(1, 3), (7, 9)]).spoken(words) == words


@pytest.mark.parametrize("supplied", [True, False], ids=["sidecar", "older project"])
def test_a_loud_moment_cannot_restore_a_removed_sentence(tmp_path, monkeypatch, supplied):
    from .test_edges import _cut_ctx

    spec = [("Ready.", 1, 3), ("Stop.", 12, 12.5), ("Done.", 16, 18)]
    ctx = _cut_ctx(tmp_path, spec, [], 20, edits={"schema": "rushes.edits/2", "cut": [1]}, aligned=False)
    _sound(ctx.w("voice.wav"), _swell([(1, 3, 0.02), (4, 10, 0.1), (10, 15, 0.3), (16, 18, 0.02)], 20))
    if supplied:
        (ctx.take / "transcript.json").write_text(json.dumps({"language": "en", "words": _rows(spec)}), encoding="utf-8")
        T.transcribe(ctx.for_stage("transcribe"))
    record = read_artifact(ctx.w("transcribe.json"), "transcribe")
    assert (record["engine"] == "sidecar") == supplied and "voice_checked" not in record
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda wav: [(1, 3), (16, 18)])
    monkeypatch.setattr("rushes.stages.cut.black_picture", lambda *args: [(8, 10)])
    edl = build_edl(ctx.for_stage("cut"))
    assert edl["kept_sentences"] == [0, 2]
    assert all(p["src1"] <= 12 or p["src0"] >= 12.5 for p in edl["pieces"])
    assert not edl.get("stray_words")
    assert any(p.get("loud") and p["src0"] == 10 and p["src1"] > 11 for p in edl["pieces"])


@pytest.fixture
def launch(tmp_path, monkeypatch):
    """Two words without a full stop, far from either voice, cover the visible part of a roar."""
    import subprocess

    ctx = _ctx(tmp_path, **{"plan.llm": False})
    clip = ctx.take / "burst.mkv"
    noise = (
        "anoisesrc=r=16000:d=14:seed=7,volume='if(between(t,3.5,10),if(lt(t,6),0.6,0.28),"
        "if(between(t,0.45,2.35)+between(t,11,13),0.05,0.001))':eval=frame"
    )
    dark = "drawbox=color=black:t=fill:enable='between(t,6,10.5)'"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=20:d=14", "-f", "lavfi", "-i", noise,
         "-vf", dark, "-c:a", "pcm_s16le", clip, "-map", "1:a", ctx.w("voice.wav")], check=True
    )  # fmt: skip
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(clip), "duration": 14.0, "width": 160, "height": 90, "fps": 20.0})
    said = [("Get", 0.5, 1.3), ("ready.", 1.4, 2.3), ("All", 11, 11.9), ("done.", 12, 13)]
    invented = [("look", 3.6, 4.55), ("here", 5.25, 6.15)]
    heard = [(0.5, 2.3), (11, 13)]

    def listen(*args, language_out, detect_only=False, **kw):
        language_out.update(language="en", confidence=0.99)
        return [] if detect_only else _rows([*said[:2], *invented, *said[2:]])

    monkeypatch.setattr(T, "asr_engine", lambda ctx, sidecar=True: "faster-whisper")
    monkeypatch.setattr(T, "align_mode", lambda *args: ("none", "no aligner"))
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "asr"))
    monkeypatch.setattr(T, "faster_whisper", listen)
    monkeypatch.setattr(voice_activity, "has_detector", lambda: True)
    monkeypatch.setattr(Ear, "heard", lambda self, a, b: 0.0)
    for name in ("rushes.voice_activity", "rushes.stages.cut", "rushes.transcript_fit"):
        monkeypatch.setattr(f"{name}.speech_spans", lambda wav: heard)
    row = {"path": str(clip), "kind": "video", "dir": str(tmp_path / "look")}
    return ctx, row, invented


def test_private_words_in_noise_cannot_play(launch, monkeypatch):
    from rushes.stages.scan import scan

    ctx, _, invented = launch
    invented[0] = ("Lime", 4.10, 4.55)
    monkeypatch.setattr(Ear, "heard", lambda self, a, b: 0.192)
    ctx.profile.values.update({"scan.words": ["Lime"], "scan.on_hit": "cut", "scan.ocr": False, "scan.secrets": False})
    _edit(ctx)
    scan(ctx.for_stage("scan"))
    assert read_artifact(ctx.w("scan.json"), "scan")["dropped_sentences"] == [1]
    assert all(p["src1"] <= 4.1 or p["src0"] >= 4.55 for p in read_artifact(ctx.w("edl.json"), "edl")["pieces"])


def test_the_launch_cannot_restore_a_cut_sentence(launch):
    ctx, _, _ = launch
    (ctx.take / "edits.json").write_text('{"schema":"rushes.edits/2","cut":[1]}', encoding="utf-8")
    assert all(p["src1"] <= 3.6 for p in _edit(ctx)["pieces"])


@pytest.mark.parametrize("start,end", [(4, 4.6), (5.6, 6.15)])
def test_approved_loud_parts_never_restore_a_word(launch, start, end):
    from rushes.storyboard import approve, bind, edits, pins

    ctx, source, invented = launch
    invented[:] = [("look", start, end)]
    _edit(ctx)
    words = read_artifact(ctx.w("words.json"), "words")
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    source["words"] = read.hear_words(source, ctx.for_stage("storyboard"), 1)["words"]
    clip = row("burst.mkv", "talk", words, [shot(0, 14)], 14, kind="video", loud=read.loud_parts(source, 8))
    look, prof = {"files": [clip], "library": []}, profile()
    units = board.units_of(look, prof)
    plan = propose.rules_plan(look, units, prof)
    plan.fixed, plan.starts = True, set(plan.order)
    doc = board.lay_out(look, units, plan, prof)
    files = {clip["name"]: words}
    said = edits.words_of(doc, files)
    drop = {f"beats/{b['id']}/keep": {"keep": False} for b in doc["beats"] if "look" in b["heard"]["text"].lower()}
    approved = approve._frozen((doc, "test", drop, said, files), None, "talking-head", "person")
    rows = bind.fit(approved, words, ing)
    pins.write(ctx.work, bind.pins_of(approved, rows))
    pieces = build_edl(ctx.for_stage("cut"))["pieces"]
    assert all(2 not in r["words"] for r in rows)
    assert all(p["src1"] <= start or end <= p["src0"] for p in pieces)
    assert any(not p["sids"] for p in pieces)
    assert all(not said[b["id"]]["words"] for b in [*doc["beats"], *doc["left_out"]] if not b["heard"]["text"])


@pytest.mark.parametrize("late", [False, True])
def test_words_in_noise_cannot_move_the_loud_moment_into_black(launch, late):
    from rushes.media import black_runs

    ctx, row, invented = launch
    if late:
        invented[0] = ("look", 4.5, 4.95)
    edl = _edit(ctx)
    expected = ["Get", "ready.", "look", "here", "All", "done."]
    assert [w["w"] for w in read_artifact(ctx.w("words.json"), "words")] == expected
    row["words"] = read.hear_words(row, ctx.for_stage("storyboard"), 1)["words"]
    assert [w["w"] for w in row["words"]] == expected
    # The word cut already plays part or all of the launch. Keep each frame once, including the ends of both words.
    played = [p for p in edl["pieces"] if p["src0"] < 5.95 and p["src1"] > 3.3]
    assert played[0]["src0"] == pytest.approx(3.2, abs=0.1) and played[-1]["src1"] >= 6.15
    assert all(a["src1"] == b["src0"] for a, b in zip(played, played[1:]))
    assert all(not black_runs(row["path"], p["src0"], p["src1"]) for p in edl["pieces"] if p.get("loud"))
    assert any("picture is black" in r["why"] for r in edl["left_out"])
    assert not read.loud_parts(row, 8.0)  # no full second of the roar between transcript words


def test_an_edit_plays_writes_and_names_none_of_them(take):
    edl = _edit(take)
    spoken_parts = [p for p in edl["pieces"] if p["sids"]]
    assert spoken_parts and all(p["src1"] < ROAR[0] or p["src0"] > ROAR[1] for p in spoken_parts)
    captions(take.for_stage("captions"))
    package(take.for_stage("package"))
    written = [w[2].strip(".,").lower() for w in read_artifact(take.w("words_out.json"), "words_out")]
    assert written == [w.strip(".").lower() for w, _, _ in SAID]
    named = json.dumps([json.loads(take.w(f).read_text(encoding="utf-8")) for f in ("titles.json", "plan.json", "copy.json")])
    named += take.o("description.txt").read_text(encoding="utf-8")
    assert "harbour" in named.lower() and not re.search(r"\b(data|satellite)\b", named, re.I)
    record = read_artifact(take.w("transcribe.json"), "transcribe")
    assert len(record["no_voice"]) == len(INVENTED)  # and it says so


@pytest.mark.parametrize("real", [False, True], ids=["nobody in it", "somebody calls in it"])
def test_the_same_parts_of_the_roar_play_with_and_without_a_storyboard(take, monkeypatch, real):
    if real:  # the detector misses the line, the aligner finds its letters: it stays, and both go around it
        line = _rows([("Mind", 20.0, 20.3), ("your", 20.4, 20.6), ("head.", 20.7, 21.0)], aligned=True)
        both = sorted([*_rows([*SAID, *INVENTED[:9]]), *line], key=lambda w: w["t0"])
        engine = type("Hears", (), {"run": lambda self, req, ctx: asr.AsrRes([dict(w) for w in both], "en", version="1")})
        monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: engine(), raising=False)
    edl = _edit(take)
    moments = [p for p in edl["pieces"] if p.get("loud")]
    folder = take.take / "_rushes"
    r = read.look_at_file(take.take / "a.wav", take.take, folder / "hashes.json", folder / read.LOOK_DIR)
    words = read.hear_words(r, take.for_stage("storyboard"), 1)["words"]
    assert [w["w"] for w in words] == [w["w"] for w in read_artifact(take.w("words.json"), "words")]
    assert len(words) == len(SAID) + 3 * real
    r |= {"words": [dict(w, i=i) for i, w in enumerate(words)]}
    talk = row("a.wav", "talk", r["words"], [shot(0.0, 44.0, 0.0)], 44.0, kind="sound", loud=read.loud_parts(r, 8.0))
    look, prof = {"files": [talk], "library": []}, profile()
    units = board.units_of(look, prof)
    doc = board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)
    parts = [(b["at"]["t0"], b["at"]["t1"]) for b in doc["beats"] if not b["heard"]["text"]]
    assert len(parts) == 1 + real
    near = 0.4 if real else 0.1  # beside a line the cut leaves the word its room, a few frames more than the storyboard says
    assert parts == [pytest.approx((x["src0"], x["src1"]), abs=near) for x in moments]
    rest = [(b["at"]["t0"], b["at"]["t1"]) for b in doc["left_out"] if not b["heard"]["text"]]
    assert rest == [pytest.approx((x["src0"], x["src1"]), abs=near) for x in edl["left_out"]]


def test_the_storyboard_measures_the_voice_by_the_words_it_is_heard_in(take, monkeypatch):
    """Words written into the quiet say nothing about how loud the voice is: with them, any sound would be a loud moment."""
    y = _noise([], 44.0, [(1.0, 6.6)])
    y[20 * RATE : 25 * RATE] += (0.04 * np.random.default_rng(4).standard_normal(5 * RATE)).astype(np.float32)
    sf.write(take.take / "a.wav", y, RATE)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(1.0, 6.6)])
    folder = take.take / "_rushes"
    r = read.look_at_file(take.take / "a.wav", take.take, folder / "hashes.json", folder / read.LOOK_DIR)
    quiet = [(f"w{k}", 28.0 + k, 28.6 + k) for k in range(12)]
    assert read.loud_parts(r | {"words": _rows([*SAID[:8], *quiet])}, 8.0) == []


def test_a_short_detection_does_not_confirm_an_ordinary_line(take, monkeypatch):
    monkeypatch.setitem(globals(), "INVENTED", [("Thank", 22.1, 22.4), ("you.", 22.45, 22.75)])
    edl = _edit(take)
    captions(take.for_stage("captions"))
    assert [w[2] for w in read_artifact(take.w("words_out.json"), "words_out")] == [w for w, _, _ in SAID]
    assert not any(p["src0"] <= 22.1 < p["src1"] for p in edl["pieces"])


@pytest.mark.parametrize("alignment", [{}, {"aligned": True}])
def test_every_line_with_too_little_voice_is_checked_again(tmp_path, monkeypatch, alignment):
    checked = []
    monkeypatch.setattr(Ear, "heard", lambda self, a, b: checked.append((a, b)) or 0.0)
    wav = _sound(tmp_path / "a.wav", _around(0.005))
    for n in range(1, 21):
        line = _rows([(f"Word{k}", 5 + 0.2 * k, 5.18 + 0.2 * k) for k in range(n)], **alignment)
        end = line[-1]["t1"]
        words = _rows([("One.", 1.0, 3.0)]) + line
        ear = Ear(wav, [(1.0, 3.0), (5, 5 + 0.15 * n)])
        assert ear.spoken(words) == words
        assert checked.pop() == (5, end)


def test_a_line_with_one_long_word_still_gets_a_second_listen(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(Ear, "heard", lambda self, a, b: checked.append((a, b)) or 0.6)
    words = _rows([*AT_ONCE[:-1], ("spring.", 5.1, 5.7)])
    ear = Ear(_sound(tmp_path / "a.wav", _around(0.005)), [(1.0, 3.0), (5, 5.35)])
    assert ear.spoken(words) == words
    assert checked == [(5, 5.7)]


def test_a_short_countdown_keeps_the_same_launch_with_a_storyboard(take, monkeypatch):
    countdown = [("Three,", 1, 1.3), ("two,", 1.35, 1.6), ("one,", 1.65, 1.9), ("go!", 2, 2.25)]
    monkeypatch.setitem(globals(), "SAID", countdown)
    monkeypatch.setitem(globals(), "INVENTED", [])
    for name in ("rushes.voice_activity", "rushes.stages.cut", "rushes.transcript_fit"):
        monkeypatch.setattr(f"{name}.speech_spans", lambda wav: [(1.0, 2.25)])
    for path in (take.w("voice.wav"), take.take / "a.wav"):
        _sound(path, _noise([(5, 36)], 44, [(1, 2.25)]))
    edl = _edit(take)
    folder = take.take / "_rushes"
    r = read.look_at_file(take.take / "a.wav", take.take, folder / "hashes.json", folder / read.LOOK_DIR)
    words = read.hear_words(r, take.for_stage("storyboard"), 1)["words"]
    assert (
        [w["w"] for w in words] == [w["w"] for w in read_artifact(take.w("words.json"), "words")] == [w for w, _, _ in countdown]
    )
    r["words"] = [dict(w, i=i) for i, w in enumerate(words)]
    clip = row("a.mp4", "footage", r["words"], [shot(0, 44, 0)], 44, kind="video", loud=read.loud_parts(r, 8))
    read.give_roles([clip])
    assert clip["role"] == "talk"
    look, prof = {"files": [clip], "library": []}, profile()
    units = board.units_of(look, prof)
    doc = board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)
    parts = [(b["at"]["t0"], b["at"]["t1"]) for b in doc["beats"] if not b["heard"]["text"]]
    (moment,) = [p for p in edl["pieces"] if p.get("loud")]
    assert parts == [pytest.approx((moment["src0"], moment["src1"]), abs=0.1)]
