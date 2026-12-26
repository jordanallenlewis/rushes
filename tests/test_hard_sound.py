"""Sound as microphones and cables really leave it: one channel upside down, only one side, more channels than two."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes import media
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.util import jload

from .conftest import SAMPLE

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
RATE = 16000


def voice(seconds: float = 4.0, level: float = 0.2) -> np.ndarray:
    """Something that starts and stops as speech does, over the faint noise of a room."""
    t = np.arange(int(seconds * RATE)) / RATE
    said = np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 540 * t)
    return (level * said * (np.sin(2 * np.pi * 1.5 * t) > 0) + 1e-3 * np.random.default_rng(3).standard_normal(len(t))) / 1.5


def _loud(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x))))


def _take(tmp_path, *channels: np.ndarray):
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    wav = tmp_path / "sound.wav"
    sf.write(wav, np.stack(channels, axis=1).astype(np.float32), RATE, subtype="FLOAT")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4", "-i", wav, "-c:v", "libx264"]
        + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k", take / "main.mp4"],
        check=True,
    )
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.stage = "ingest"
    return ctx


def _heard(ctx: Ctx) -> np.ndarray:
    from rushes.stages.ingest import ingest

    ingest(ctx)
    return sf.read(ctx.w("voice.wav"), dtype="float32")[0]


@pytest.mark.parametrize("other", [-1.0, -0.8])
def test_a_microphone_with_one_channel_upside_down_is_heard(tmp_path, other):
    v = voice()
    ctx = _take(tmp_path, v, other * v)
    assert _loud(_heard(ctx)) == pytest.approx(_loud(v), rel=0.1)
    assert any("channel" in w for w in jload(ctx.w("ingest.json"))["warnings"])


@pytest.mark.parametrize("case", ["same", "left only", "stereo room"])
def test_other_stereo_sound_is_mixed_as_before(tmp_path, case):
    v = voice()
    noise = 0.05 * np.random.default_rng(5).standard_normal((2, len(v)))
    pair = {"same": (v, v), "left only": (v, 0 * v), "stereo room": (v + noise[0], 0.7 * v + noise[1])}[case]
    ctx = _take(tmp_path, *pair)
    plain = tmp_path / "plain.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", ctx.take / "main.mp4", "-ac", "1", "-ar", "48000"] + ["-c:a", "pcm_f32le", plain],
        check=True,
    )
    np.testing.assert_allclose(_heard(ctx), sf.read(plain, dtype="float32")[0], atol=1e-4)
    assert jload(ctx.w("ingest.json"))["warnings"] == []


@settings(deadline=None, max_examples=40)
@given(left=st.floats(-1, 1), right=st.floats(-1, 1))
def test_mono_never_loses_a_voice_both_channels_hold(left, right):
    """Whatever the two channels are of one voice, the mono sound keeps it within 10 dB of the louder one."""
    v = voice(1.0)
    pair = np.stack([left * v, right * v], axis=1)
    k = media.lone_channel([pair], RATE)
    mono = pair[:, k] if k is not None else pair.mean(axis=1)
    assert _loud(mono) >= 0.3 * max(_loud(pair[:, 0]), _loud(pair[:, 1]))


def _hum(n: int, level: float, tones: int = 7) -> np.ndarray:
    """What a cable picks up from the mains: 50 Hz and its overtones."""
    t = np.arange(n) / RATE
    return level * sum(np.sin(2 * np.pi * 50 * k * t + k) / k for k in range(1, tones + 1))


@pytest.mark.parametrize("tones", [1, 7, 40], ids=["50 Hz", "a hum", "a buzz"])
@pytest.mark.parametrize("level", [0.05, 0.3])
def test_a_hum_that_the_mix_takes_away_never_comes_back(tmp_path, tones, level):
    """The voice is the same in both channels and only the hum lies upside down in one: the mix is the clean voice. It was
    taken for a voice that cancels itself out, and one side alone was 54 dB worse."""
    v = voice()
    hum = _hum(len(v), level, tones)
    ctx = _take(tmp_path, v + hum, v - hum)
    heard = _heard(ctx)[::3][: len(v)]
    v = v[: len(heard)] * float(heard @ v[: len(heard)] / (v[: len(heard)] @ v[: len(heard)]))  # the mix is a little louder
    assert _loud(heard - v) < 0.1 * _loud(v) and jload(ctx.w("ingest.json"))["warnings"] == []


def test_a_hum_that_comes_and_goes_is_no_voice_either():
    """A lamp that is switched on: under the band of speech, so it does not decide."""
    v = voice(8.0)
    hum = _hum(len(v), 0.8, 4) * (np.arange(len(v)) > len(v) / 2)
    assert media.lone_channel([np.stack([v + hum, v - hum], axis=1)], RATE) is None


@pytest.mark.parametrize("level", [0.01, 0.1])
def test_a_voice_that_cancels_is_heard_through_a_hum(level):
    v = voice()
    hum = _hum(len(v), level)
    assert media.lone_channel([np.stack([v + hum, hum - v], axis=1)], RATE) is not None  # the mix is only hum
    assert media.lone_channel([np.stack([v + hum, -v - hum], axis=1)], RATE) is not None  # the mix is nothing


def test_a_tone_that_never_pauses_is_not_lost_either():
    t = np.arange(4 * RATE) / RATE
    x = 0.2 * np.sin(2 * np.pi * 1000 * t)
    assert media.lone_channel([np.stack([x, -x], axis=1)], RATE) is not None


def test_the_storyboard_and_the_studio_hear_it_too(tmp_path):
    from rushes.storyboard.read import look_at_file, voice_files

    v = voice()
    ctx = _take(tmp_path, v, -v)
    row = look_at_file(ctx.take / "main.mp4", ctx.take, tmp_path / "hashes.json", tmp_path / "read")
    assert _loud(sf.read(voice_files(row)[1], dtype="float32")[0]) == pytest.approx(_loud(v), rel=0.1)


@pytest.mark.parametrize(("ends", "lead"), [(0.71, 60), (0.73, 60), (0.755, 0), (0.76, 0)])
def test_one_word_is_brought_to_its_level_without_leaning_on_the_limiter(tmp_path, ends, lead):
    """The first word of the sample take with quiet around it. Its loudness is the mean of a few blocks and jumps when one
    of them falls out of the measure; the limiter then worked for 26 to 35 % of the time, where the check allows 5 %."""
    from rushes.audio import chain

    src = tmp_path / "word.wav"
    cmd = ["ffmpeg", "-v", "error", "-ss", "0.4", "-t", "4", "-i", SAMPLE / "take.mp4", "-vn", "-ac", "1", "-ar", "48000"]
    word = f"afade=t=out:st={ends}:d=0.05,volume=0:enable='gt(t,0.8)',adelay={lead},atrim=0:1.4"
    subprocess.run([*cmd, "-af", word, "-c:a", "pcm_f32le", src], check=True)
    spoken = [(0.16 + lead / 1000, 0.72 + lead / 1000)]
    rep = chain.finish(src, spoken, {"target_lufs": -14.0}, tmp_path / "work")
    assert rep["limiter_share"] < 0.05 and abs(rep["out"]["I"] + 14.0) <= 1.0


@pytest.mark.parametrize("detector", ["installed", "missing"])
def test_a_talk_nobody_transcribed_still_gets_a_voice_finish(tmp_path, monkeypatch, detector):
    """No recogniser is installed: no words, but that is no proof that nobody speaks. The sample take itself could not be
    finished; its voice was treated as sound without speech, and the limiter worked 18 % of the time."""
    from rushes import listened
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages import audio as A

    ctx = _take(tmp_path, voice(), voice())
    ctx.stage = "audio"
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "3.5", "-t", "8", "-i", SAMPLE / "take.mp4", "-vn", "-ac", "1", "-ar", "48000"]
    subprocess.run([*cmd, "-c:a", "pcm_f32le", ctx.w("voice.wav")], check=True)
    write_artifact(ctx.w("words.json"), "words", [])
    record = {"engine": "none", "words": 0, "sentences": 0, "timing": "none", "verbatim": False, "vocabulary": [], "unheard": []}
    write_artifact(ctx.w("transcribe.json"), "transcribe", record)
    spans = [(0.4, 5.0)] if detector == "installed" else None
    monkeypatch.setattr(listened, "speech_spans", lambda _p: spans)
    assert listened.transcript(ctx.w("words.json")) is None
    piece = {"rush": "main", "src0": 0.0, "src1": 8.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 200, "sids": []}
    edl = {"engine": "silence", "fps": 25.0, "out_fps": 25.0, "source": "main.mp4", "runtime": 8.0, "source_duration": 8.0}
    edl |= {k: [] for k in ("cut_sentences", "kept_sentences", "chapters", "reject", "warnings")}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"pieces": [piece]})
    A.audio(ctx)  # raises when a gate fails
    rep = read_artifact(ctx.w("audio.json"), "audio")
    assert "no_speech" not in rep and rep["limiter_share"] < 0.05


@pytest.mark.parametrize(
    ("engine", "sound", "spans", "silent"),
    [
        ("none", "voice", [(0.4, 3.0)], False),
        ("none", "voice", None, False),
        ("none", "voice", [], True),  # the detector hears music or noise, no voice
        ("none", "nothing", None, True),
        ("none", "noise", None, True),
        ("faster-whisper", "voice", [(0.4, 3.0)], True),  # a recogniser listened and found no word
    ],
)
def test_no_words_mean_no_speech_only_when_somebody_listened(tmp_path, monkeypatch, engine, sound, spans, silent):
    import json

    from rushes import listened
    from rushes.audio import soundrun

    noise = 0.1 * np.random.default_rng(1).standard_normal(4 * RATE)
    x = {"voice": voice(), "noise": noise, "nothing": np.zeros(4 * RATE)}[sound]
    sf.write(tmp_path / "voice.wav", x.astype(np.float32), RATE, subtype="FLOAT")
    (tmp_path / "words.json").write_text('{"schema": "rushes.words/1", "words": []}')
    record = {"schema": "rushes.transcribe/1", "engine": engine, "timing": "none"}
    (tmp_path / "transcribe.json").write_text(json.dumps(record))
    monkeypatch.setattr(listened, "speech_spans", lambda _p: spans)
    assert soundrun.no_speech(listened.transcript(tmp_path / "words.json"), []) is silent


def test_joined_clips_keep_the_voice_of_the_one_that_is_upside_down(tmp_path):
    from rushes.artifacts import read_artifact

    v = voice()
    ctx = _take(tmp_path, v, v)
    (ctx.take / "main.mp4").rename(ctx.take / "clip1.mp4")
    _take(tmp_path, v, -v)
    (ctx.take / "main.mp4").rename(ctx.take / "clip2.mp4")
    ctx.profile.values["ingest.clips"] = "clip*"
    x = _heard(ctx)
    first, second = np.split(x[: len(x) // 2 * 2], 2)
    assert _loud(second) > 0.5 * _loud(first) > 0
    assert len(read_artifact(ctx.w("ingest.json"), "ingest")["clips"]) == 2


def test_the_waveform_shows_a_voice_whose_channels_cancel(tmp_path):
    pytest.importorskip("starlette")
    from rushes.serve.media import _base_peaks

    v = voice()
    ctx = _take(tmp_path, v, -v)
    peaks = _base_peaks(ctx.take / "main.mp4", "main.mp4", {}, 0)["peaks"]
    assert max(b for _a, b in peaks) > 0.1


def _with_a_burst(folder: Path, name: str, codec: str, loudest: float) -> Path:
    """Four seconds of a quiet tone with 20 ms of noise at ``loudest`` times full scale from 2 s on."""
    x = 0.2 * np.sin(2 * np.pi * 300 * np.arange(4 * 48000) / 48000)
    x[96000:96960] = loudest * np.sign(np.sin(2 * np.pi * 900 * np.arange(960) / 48000))
    sf.write(folder / "raw.wav", x.astype(np.float32), 48000, subtype="FLOAT")
    argv = ["ffmpeg", "-v", "error", "-y", "-i", folder / "raw.wav", "-c:a", codec, "-b:a", "256k", folder / name]
    subprocess.run(argv, check=True)
    return folder / name


def _voice_of(tmp_path, src: Path) -> tuple[np.ndarray, list[str]]:
    from rushes.media import audio_streams, probe
    from rushes.stages.ingest import _voice_track

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    info: dict = {"warnings": []}
    _voice_track(ctx, info, src, audio_streams(probe(src)))
    return sf.read(ctx.w("voice.wav"), dtype="float32")[0], info["warnings"]


def test_a_burst_that_no_recording_can_hold_is_silenced(tmp_path):
    """Damaged sound can decode to a bang 20 times louder than a recording can be."""
    voice, warnings = _voice_of(tmp_path, _with_a_burst(tmp_path, "card.mp3", "libmp3lame", 20.0))
    assert np.abs(voice).max() < 1.0
    assert any("card.mp3" in w and "damaged from 1.9 to 2.1 s" in w for w in warnings)
    assert np.abs(voice[: int(1.9 * 48000)]).max() > 0.15 and np.abs(voice[int(2.1 * 48000) :]).max() > 0.15


@pytest.mark.parametrize(("name", "codec", "loudest"), [("loud.mp3", "libmp3lame", 1.0), ("field.wav", "pcm_f32le", 20.0)])
def test_a_loud_sound_that_a_recording_can_hold_stays(tmp_path, name, codec, loudest):
    voice, warnings = _voice_of(tmp_path, _with_a_burst(tmp_path, name, codec, loudest))
    assert np.abs(voice).max() > 0.8 * loudest and warnings == []


def _damaged_sample(tmp_path) -> Path:
    """The sample take with 20,000 random bytes in it: behind them the decoder makes a roar until the end of the file."""
    import random

    data, dice = bytearray((SAMPLE / "take.mp4").read_bytes()), random.Random(1)
    i = int(len(data) * 0.45)
    data[i : i + 20_000] = bytes(dice.randint(0, 255) for _ in range(20_000))
    (tmp_path / "take.mp4").write_bytes(data)
    return tmp_path / "take.mp4"


def test_the_good_sound_behind_a_damaged_place_is_kept(tmp_path):
    voice, warnings = _voice_of(tmp_path, _damaged_sample(tmp_path))
    raw = ["ffmpeg", "-v", "error", "-i", SAMPLE / "take.mp4", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
    whole = np.frombuffer(subprocess.run(raw, capture_output=True, check=True).stdout, np.float32)
    assert np.abs(voice).max() < 1.0
    for t in (5, 15, 32, 40, 47):  # the same sound at the same time, before and behind the damage
        a, b = (x[t * 48000 : (t + 2) * 48000] for x in (voice, whole))
        assert np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)) > 0.95, t
    assert "from 2" in warnings[-1] and "louder than any recording" in warnings[-1]


@pytest.mark.parametrize("seed", [100, 103, 104, 109])
def test_the_voice_behind_unreadable_sound_stays_with_its_picture(tmp_path, seed):
    """The decoder leaves out what it cannot read; the voice behind it then came up to two seconds early."""
    import random

    from scipy.signal import correlate

    dice, data = random.Random(seed), (SAMPLE / "take.mp4").read_bytes()
    size, at = dice.randint(2000, 40_000), int(len(data) * dice.uniform(0.1, 0.7))
    (tmp_path / "card.mp4").write_bytes(data[:at] + dice.randbytes(size) + data[at + size :])
    voice, warnings = _voice_of(tmp_path, tmp_path / "card.mp4")
    raw = ["ffmpeg", "-v", "error", "-i", SAMPLE / "take.mp4", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
    whole = np.frombuffer(subprocess.run(raw, capture_output=True, check=True).stdout, np.float32)
    match = correlate(voice[44 * 48000 : 50 * 48000], whole[46 * 48000 : 47 * 48000], "valid", "fft")
    assert np.argmax(match) / 48000 == pytest.approx(2.0, abs=0.002)
    assert abs(len(voice) - len(whole)) < 48 and any("card.mp4 cannot be read" in w for w in warnings)


@pytest.mark.parametrize("late", [0.0, 0.08, 0.5])
def test_sound_behind_a_roar_keeps_its_time_when_it_starts_late(tmp_path, monkeypatch, late):
    """The sound of many recordings starts a little after the picture; the part read afresh was moved by that much."""
    from rushes.stages import ingest as I

    x = 0.3 * np.sin(2 * np.pi * 900 * np.arange(16 * 48000) / 48000) * (np.arange(16 * 48000) % 48000 < 2400)
    sf.write(tmp_path / "beeps.wav", x.astype(np.float32), 48000)
    argv = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=16", "-itsoffset", str(late)]
    argv += ["-i", tmp_path / "beeps.wav", "-c:v", "libx264", "-c:a", "aac", tmp_path / "cam.mp4"]
    subprocess.run(argv, check=True)
    before, _ = _voice_of(tmp_path, tmp_path / "cam.mp4")
    real = I.silence_bursts

    def confused(wav: Path, again) -> list:  # noqa: ANN001 - the decoder roars from 5 s to 12 s
        y, rate = sf.read(wav, dtype="float32")
        y[5 * rate : 12 * rate] = 20.0
        sf.write(wav, y, rate, subtype="FLOAT")
        return real(wav, again)

    monkeypatch.setattr(I, "silence_bursts", confused)
    after, warnings = _voice_of(tmp_path, tmp_path / "cam.mp4")
    assert len(after) == len(before) and "to 5.1 s" in warnings[-1]
    np.testing.assert_allclose(after[6 * 48000 :], before[6 * 48000 :], atol=0.02)


def test_joined_clips_whose_sound_is_short_stay_in_step(tmp_path):
    """Cameras often write a little less sound than picture; from clip to clip the voice came earlier."""
    take = tmp_path / "take"
    take.mkdir()
    beep = "aevalsrc='0.5*sin(2*PI*900*t)*between(t,1,1.05)':s=48000:d=3.7"
    for k in range(4):
        argv = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4", "-f", "lavfi", "-i", beep]
        subprocess.run([*argv, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", take / f"clip{k}.mp4"], check=True)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.profile.values["ingest.clips"] = "clip*"
    ctx.stage = "ingest"
    loud = np.flatnonzero(np.abs(_heard(ctx)) > 0.1) / 48000
    starts = loud[np.concatenate([[True], np.diff(loud) > 1])]
    spans = [c["t0"] for c in jload(ctx.w("ingest.json"))["clips"]]
    np.testing.assert_allclose(starts, np.array(spans) + 1, atol=0.03)
    assert not any("damaged" in w for w in jload(ctx.w("ingest.json"))["warnings"])


def _retimed(tmp_path, when: str, *more: str) -> Path:
    """Eight seconds of the sample's voice whose packets carry other times (``when``, in seconds), as recorders write them."""
    argv = ["ffmpeg", "-v", "error", "-y", "-t", "8", "-i", SAMPLE / "take.mp4", "-vn", "-c:a", "aac", tmp_path / "steady.m4a"]
    subprocess.run(argv, check=True)
    argv = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        tmp_path / "steady.m4a",
        "-c",
        "copy",
        "-bsf:a",
        ",".join([f"setts=ts={when}", *more]),
    ]
    subprocess.run([*argv, tmp_path / "rec.mkv"], check=True)
    return tmp_path / "rec.mkv"


DAMAGED = "noise=amount=2*eq(n\\,150):drop=0"  # one packet


@pytest.mark.parametrize("damage", [(), (DAMAGED,)])
@pytest.mark.parametrize(
    "when",
    [
        "TS*1.02",
        "TS*0.98",
        "TS+(random(0)*2-1)*0.03/TB",
        "TS+if(lt(mod(N+60\\,120)\\,20)\\,0.15\\,0)/TB",
        "TS+(random(0)*2-1)*0.12/TB",
        "TS+if(lt(mod(N+150\\,200)\\,60)\\,0.15\\,0)/TB",
    ],
    ids=["drifts slow", "drifts fast", "shakes", "late for a while", "shakes hard", "late for long"],
)
def test_no_word_is_cut_where_only_the_clock_of_a_recorder_shakes(tmp_path, when, damage):
    voice, _ = _voice_of(tmp_path, _retimed(tmp_path, when, *damage))
    steady, _ = _voice_of(tmp_path, _retimed(tmp_path, "TS"))
    assert abs(len(voice) - len(steady)) <= 2 * 1024  # nothing dropped, no silence put in but for the damaged packet
    n = 2 * 48000
    np.testing.assert_allclose(voice[:n], steady[:n], atol=1e-3)


@settings(max_examples=300, deadline=None)
@example(lost={5}, shake=0.0005, drift=-0.0008366595089735914, late=0.0)
@given(
    lost=st.sets(st.integers(5, 390), max_size=30),
    shake=st.sampled_from([0.0, 0.0005, 0.001]),
    drift=st.floats(-0.001, 0.001),
    late=st.floats(0, 1),
)
def test_every_hole_is_found_where_it_is(lost, shake, drift, late):
    size, dice = 1024 / 48000, np.random.default_rng(1)
    kept = [k for k in range(400) if k not in lost]
    times = [late + k * size * (1 + drift) + shake * dice.uniform(-1, 1) for k in kept]
    text = "\n".join(f"[x] n:0 pts:0 pts_time:{t:.7g} fmt:fltp channels:1 rate:48000 nb_samples:1024 x" for t in times)
    holes = media.read_clock(text.splitlines()).holes
    starts = [k for k in sorted(lost) if k - 1 not in lost]
    assert len(holes) == len(starts) and all(t == pytest.approx(late + k * size, abs=0.03) for (t, _), k in zip(holes, starts))
    assert sum(s for _, s in holes) == pytest.approx(len(lost) * size, abs=0.03)


def test_sound_that_is_mostly_damaged_is_refused_in_plain_words(tmp_path):
    from rushes.pipeline import StageFailed

    x = np.where(np.arange(8 * 48000) < 4 * 48000, 0.1, 20.0).astype(np.float32)
    sf.write(tmp_path / "raw.wav", x * np.sign(np.sin(np.arange(len(x)) / 9)).astype(np.float32), 48000, subtype="FLOAT")
    subprocess.run(["ffmpeg", "-v", "error", "-i", tmp_path / "raw.wav", "-b:a", "256k", tmp_path / "card.mp3"], check=True)
    with pytest.raises(StageFailed, match="card.mp3 is damaged: 4 of 8 s cannot be read") as e:
        _voice_of(tmp_path, tmp_path / "card.mp3")
    assert e.value.fix and e.value.detail


def test_sound_with_half_of_it_unreadable_is_refused_too(tmp_path):
    """There the decoder is not loud, it leaves everything out: twelve seconds of the film had no voice."""
    import random

    from rushes.pipeline import StageFailed

    data = (SAMPLE / "take.mp4").read_bytes()
    a, b = int(len(data) * 0.3), int(len(data) * 0.8)
    (tmp_path / "card.mp4").write_bytes(data[:a] + random.Random(3).randbytes(b - a) + data[b:])
    with pytest.raises(StageFailed, match="card.mp4 is damaged: 2. of 51 s cannot be read"):
        _voice_of(tmp_path, tmp_path / "card.mp4")


def test_a_burst_in_one_of_two_joined_clips_is_silenced(tmp_path):
    """Clips of different shapes are joined in float sound, which hid the burst of an MP3 track."""
    from rushes.stages.ingest import ingest

    take = tmp_path / "take"
    take.mkdir()
    _with_a_burst(tmp_path, "a.mp3", "libmp3lame", 20.0)
    for name, size in (("clip1.mp4", "320x180"), ("clip2.mp4", "180x320")):
        argv = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=25:d=4", "-i", tmp_path / "a.mp3"]
        subprocess.run([*argv, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy", take / name], check=True)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.profile.values["ingest.clips"] = "clip*"
    ctx.stage = "ingest"
    ingest(ctx)
    assert np.abs(sf.read(ctx.w("voice.wav"), dtype="float32")[0]).max() < 1.0
    assert any("damaged from 1.9 to 2.1 s, from 5.9 to 6.1 s" in w for w in jload(ctx.w("ingest.json"))["warnings"])


@settings(max_examples=40, deadline=None)
@given(at=st.lists(st.integers(0, 95_999), max_size=6), size=st.sampled_from([4.5, 300.0, float("nan"), float("inf")]))
def test_only_the_burst_and_a_moment_around_it_is_silenced(tmp_path_factory, at, size):
    from rushes.stages.ingest import silence_bursts

    wav = tmp_path_factory.mktemp("burst") / "v.wav"
    x = np.full(96_000, 0.5, np.float32)
    x[at] = size
    sf.write(wav, x, 48000, subtype="FLOAT")
    spans = silence_bursts(wav, lambda t, s: [x[round(t * 48000) :][: round(s * 48000)]])
    y = sf.read(wav, dtype="float32")[0]
    assert len(y) == len(x) and bool(spans) == bool(at)
    assert np.isfinite(y).all() and (not at or not y[at].any())
    far = np.ones(len(x), bool)
    for k in at:
        far[max(0, k - 2400) : k + 48000] = False
    assert (y[far] == 0.5).all()


@settings(max_examples=60, deadline=None)
@given(seed=st.integers(0, 999), shake=st.floats(0, 0.2), late=st.floats(0, 0.5))
def test_never_more_silence_is_put_in_than_the_clock_has_gained(seed, shake, late):
    size, dice = 1024 / 48000, np.random.default_rng(seed)
    times = np.arange(400) * size + shake * dice.uniform(-1, 1, 400) + late * (np.arange(400) % 150 > 90)
    text = "\n".join(f"[x] n:0 pts:0 pts_time:{t:.7g} fmt:fltp channels:1 rate:48000 nb_samples:1024 x" for t in times)
    holes = media.read_clock(text.splitlines()).holes
    gained = (times - times[0] - np.arange(400) * size)[-1]
    assert sum(s for _, s in holes) <= max(0.0, gained) + 2 * shake + 0.02


def test_a_damaged_packet_does_not_choose_the_channel():
    v = voice(1.0)
    left = np.stack([v, 0 * v], axis=1)
    left[500:900, 0], left[500:900, 1] = 30.0, -30.0
    assert media.lone_channel([left], RATE) is None


def test_every_other_listener_hears_a_voice_whose_channels_cancel(tmp_path, monkeypatch):
    """The footage log, the check of picture against sound, and a second camera."""
    from rushes import footage_log, sync_probe
    from rushes.stages import transcribe

    v = voice()
    ctx = _take(tmp_path, v, -v)
    clip = ctx.take / "main.mp4"

    class Heard(Exception):
        pass

    def listen(c: Ctx) -> None:
        raise Heard(_loud(sf.read(c.w("voice.wav"), dtype="float32")[0]))

    monkeypatch.setattr(transcribe, "transcribe", listen)
    with pytest.raises(Heard) as e:
        footage_log.transcript(clip, tmp_path / "log", ctx.profile, True)
    assert e.value.args[0] == pytest.approx(_loud(v), rel=0.1)

    envelopes, real = [], sync_probe._envelope
    monkeypatch.setattr(sync_probe, "_envelope", lambda au, n: envelopes.append(_loud(au)) or real(au, n))
    sync_probe.measure(clip, ranges=[(0.0, 4.0)], signal_extractor=lambda frames: np.array([float(np.mean(f)) for f in frames]))
    assert envelopes[0] == pytest.approx(_loud(v), rel=0.1)


@pytest.mark.parametrize("sides", [(1.0, 1.0), (-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0)])
def test_a_second_camera_is_lined_up_whichever_side_is_upside_down(tmp_path, sides):
    """The search for the place where two recordings match looked for a peak only; upside down it is a valley."""
    from rushes.stages.ingest import ingest

    moments = np.repeat(np.random.default_rng(2).uniform(0, 0.3, 80), RATE // 10)  # no two of them alike
    v = moments * np.random.default_rng(3).standard_normal(8 * RATE)
    ctx = _take(tmp_path, v[: 4 * RATE], v[: 4 * RATE])
    (ctx.take / "main.mp4").rename(ctx.take / "screen.mp4")
    late = v[RATE // 2 : RATE // 2 + 4 * RATE]
    _take(tmp_path, sides[0] * late, sides[1] * late)
    (ctx.take / "main.mp4").rename(ctx.take / "cam.mp4")
    ctx.profile.values |= {"ingest.cam": "cam*", "ingest.main": "screen*", "ingest.sync": "xcorr"}
    ingest(ctx)
    assert abs(jload(ctx.w("ingest.json"))["offsets"]["cam"]) == pytest.approx(0.5, abs=0.02)


@settings(max_examples=40, deadline=None)
@given(seed=st.integers(0, 9999), lag=st.integers(-8000, 8000), sign=st.sampled_from([1, -1]), noise=st.floats(0, 1))
def test_two_recordings_are_lined_up_whatever_their_sign(seed, lag, sign, noise):
    from rushes.stages.ingest import xcorr_offset

    dice = np.random.default_rng(seed)
    x = dice.standard_normal(40_000)
    a, b = x[10_000:30_000], sign * x[10_000 - lag : 30_000 - lag] + noise * dice.standard_normal(20_000)
    assert xcorr_offset(a, b, 8000)[0] == pytest.approx(lag / 8000)


def test_the_final_check_knows_that_nobody_listened(tmp_path, monkeypatch):
    import json

    from rushes import listened
    from rushes.stages import qa

    ctx = _take(tmp_path, voice(), voice())
    sf.write(ctx.w("voice.wav"), voice().astype(np.float32), RATE, subtype="FLOAT")
    ctx.w("words.json").write_text('{"schema": "rushes.words/1", "words": []}')
    ctx.w("transcribe.json").write_text(json.dumps({"schema": "rushes.transcribe/1", "engine": "none", "timing": "none"}))
    monkeypatch.setattr(listened, "speech_spans", lambda _p: [(0.4, 3.0)])
    assert qa.QARun(ctx=ctx, Q={}, master=tmp_path / "none.mp4", probe={}).transcript is None


def test_what_the_decoder_said_is_kept_when_it_gives_up(tmp_path):
    """The message says why (a full disk, a codec it does not know); only its number was left."""
    f = tmp_path / "take.mp4"
    shutil.copy(SAMPLE / "take.mp4", f)
    with pytest.raises(subprocess.CalledProcessError) as e:
        media.sound_on_clock(f, 0, ["-ac", "1"], [(tmp_path / "voice.wav", ("-c:a", "no_such_codec"))])
    assert "no_such_codec" in str(e.value.stderr) and "pts_time" not in str(e.value.stderr)
