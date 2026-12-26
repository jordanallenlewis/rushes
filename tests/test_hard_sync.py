"""Sound that does not begin with its picture, stops for a moment, comes a little short from every clip, or runs by another
clock: every word stays with its picture, in what each step listens to and in the finished film.

The recording here is a clock: with every full second the picture flashes and the sound clicks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import media
from rushes.artifacts import read_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages.ingest import ingest

from .test_hard_takes import SPOKEN, _run, _ticks, film  # noqa: F401 - film: a fixture

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
SECONDS = 24
NEAR = 0.012  # seconds: a third of a picture


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def clock(tmp_path_factory) -> Path:
    f = tmp_path_factory.mktemp("clock") / "clock.mkv"
    flash = f"color=black:s=160x90:r=25:d={SECONDS},drawbox=c=white:t=fill:enable='lt(mod(t,1),0.1)'"
    # every click is a tone of its own, so that a search for the sound of one second does not find another
    click = f"aevalsrc='0.7*sin(2*PI*(600+40*floor(t))*t)*lt(mod(t,1),0.05)+0.002*sin(2*PI*90*t)':s=48000:d={SECONDS}"
    ff("-f", "lavfi", "-i", flash, "-f", "lavfi", "-i", click, "-c:v", "libx264", "-preset", "ultrafast", "-g", 25,
       "-c:a", "pcm_s16le", f)  # fmt: skip
    return f


def _clicks(wav: Path) -> np.ndarray:
    x, rate = sf.read(wav, dtype="float32")
    level = np.abs(x[: len(x) // (rate // 1000) * (rate // 1000)]).reshape(-1, rate // 1000).max(axis=1)
    on = np.flatnonzero((level > 0.2) & (np.concatenate([[0], level[:-1]]) <= 0.2))
    return on[np.diff(on, prepend=-1000) > 300] / 1000


def _off(wav: Path) -> np.ndarray:
    """How far every click is from the full second it belongs to."""
    t = _clicks(wav)
    assert len(t) >= SECONDS // 2
    return t - np.round(t)


def _voice(tmp_path: Path, *files: Path, **values: object) -> Ctx:
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    for f in files:
        shutil.copy(f, take / f.name)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.profile.values.update({k.replace("__", "."): v for k, v in values.items()})
    ctx.stage = "ingest"
    ingest(ctx)
    return ctx


SOUND = {
    "mp4": ["-c:a", "aac"],
    "mkv": ["-c:a", "libopus"],
    "mts": ["-c:a", "ac3"],
    "avi": ["-c:a", "pcm_s16le"],
    "mov": ["-c:a", "aac"],
}


def _late(src: Path, dst: Path) -> None:
    """The microphone starts 0.4 s after the camera: the sound of that time was never recorded."""
    ff("-i", src, "-ss", 0.4, "-i", src, "-filter_complex", "[1:a]asetpts=PTS+0.4/TB[a]", "-map", "0:v", "-map", "[a]",
       "-c:v", "copy", *SOUND[dst.suffix[1:]], dst)  # fmt: skip


def _gap(src: Path, dst: Path) -> None:
    """The recorder left out 0.83 s in the middle: it wrote no packets and no error."""
    whole = dst.with_name("whole.mkv")
    ff("-i", src, "-c:v", "copy", *SOUND[dst.suffix[1:]], whole)
    ff("-i", whole, "-c", "copy", "-bsf:a", "noise=drop='between(pts*tb,9.1,9.93)'", dst)


def _late_picture(src: Path, dst: Path) -> None:
    """The camera starts to write pictures 0.6 s after the sound."""
    ff("-i", src, "-vf", "trim=start=0.6", "-c:v", "libx264", "-preset", "ultrafast", "-crf", 12, "-g", 25,
       *SOUND[dst.suffix[1:]], dst)  # fmt: skip


def _both(src: Path, dst: Path) -> None:
    late = dst.with_name("late.mkv")
    _late(src, late)
    _gap(late, dst)


@pytest.mark.parametrize("ext", ["mp4", "mkv", "mts", "mov"])
@pytest.mark.parametrize("fault", [_late, _gap, _both], ids=["starts late", "has a gap", "both"])
def test_the_sound_stays_with_its_picture(tmp_path, clock, fault, ext):
    fault(clock, tmp_path / f"talk.{ext}")
    ctx = _voice(tmp_path, tmp_path / f"talk.{ext}")
    off = _off(ctx.w("voice.wav"))
    assert np.abs(off).max() < 0.03 and np.ptp(off) < NEAR, off  # 0.03: the delay some encoders do not write down
    if fault is not _late:
        assert any(
            "of the sound of talk" in w and "missing (at 9." in w
            for w in read_artifact(ctx.w("ingest.json"), "ingest")["warnings"]
        )


def test_many_gaps_too_small_to_find_do_not_add_up(tmp_path, clock):
    """A computer that was too busy lost 10 ms of every second: 0.6 s after a minute."""
    ff("-stream_loop", 2, "-i", clock, "-map", "0:a", "-af", "asetnsamples=480,aselect='not(eq(mod(n,100),60))'",
       "-c:a", "pcm_s16le", tmp_path / "talk.mkv")  # fmt: skip
    media.sound_on_clock(tmp_path / "talk.mkv", 0, ["-ac", "1"], [(tmp_path / "v.wav", media.VOICE)])
    t = _clicks(tmp_path / "v.wav")
    assert len(t) == 3 * SECONDS and np.abs(t - np.round(t)).max() < 0.03


@pytest.mark.parametrize("change", [1.0008, 0.9992], ids=["slow", "fast"])
def test_a_sound_card_that_runs_by_another_clock_is_followed(tmp_path, clock, change):
    """The times of the packets are the computer's, and at the end of an hour the two are seconds apart."""
    ff("-stream_loop", 4, "-i", clock, "-map", "0:a", "-c:a", "aac", "-ar", 48000, tmp_path / "a.m4a")
    ff("-i", tmp_path / "a.m4a", "-c", "copy", "-bsf:a", f"setts=ts=TS*{change}", tmp_path / "talk.mkv")
    media.sound_on_clock(tmp_path / "talk.mkv", 0, ["-ac", "1"], [(tmp_path / "v.wav", ("-ar", "48000", "-c:a", "pcm_f32le"))])
    t = _clicks(tmp_path / "v.wav")
    assert np.abs(t - np.round(t / change) * change).max() < 0.03


def test_an_ordinary_recording_is_left_as_it_is(tmp_path, clock):
    for ext, how in SOUND.items():
        ff("-i", clock, "-c:v", "copy" if ext != "avi" else "mjpeg", *how, tmp_path / f"plain.{ext}")
        f = tmp_path / f"plain.{ext}"
        found, said = media.sound_on_clock(f, 0, ["-ac", "1"], [(tmp_path / "new.wav", ("-ar", "48000", "-c:a", "pcm_f32le"))])
        ff("-i", f, "-map", "0:a:0", "-ac", 1, "-ar", 48000, "-c:a", "pcm_f32le", tmp_path / "old.wav")
        new, old = (sf.read(tmp_path / n, dtype="float32")[0] for n in ("new.wav", "old.wav"))
        assert not found.holes and not found.drift and not said and found.late < 0.01, (ext, found, said)
        assert np.array_equal(new[len(new) - len(old) :], old), ext


@pytest.mark.parametrize("same", [True, False], ids=["joined as they are", "of two shapes"])
@pytest.mark.parametrize(("ext", "how"), [("mov", ["-c:a", "pcm_s16le"]), ("mp4", ["-c:a", "aac"])], ids=["MOV", "MP4"])
def test_forty_short_clips_do_not_add_up_to_half_a_second(tmp_path, clock, same, ext, how):
    """The sound of each is 12 ms shorter than its picture, as many cameras write them."""
    clips = []
    for k in range(40):
        clips.append(tmp_path / f"clip{k}.{ext}")
        size = "" if same or k else ",scale=128:72"
        ff("-i", clock, "-vf", f"trim={k % 20}:{k % 20 + 1},setpts=PTS-STARTPTS{size}", "-c:v", "libx264", "-preset", "ultrafast",
           "-af", f"atrim={k % 20}:{k % 20 + 0.988},asetpts=PTS-STARTPTS", *how, clips[-1])  # fmt: skip
    ctx = _voice(tmp_path, *clips, ingest__clips="clip*")
    t = _clicks(ctx.w("voice.wav"))
    assert len(t) == 40 and np.abs(t - np.arange(40)).max() < NEAR


@pytest.mark.parametrize("fault", [_late, _gap], ids=["starts late", "has a gap"])
def test_clips_of_two_shapes_keep_their_sound_in_step(tmp_path, clock, fault):
    fault(clock, tmp_path / "clip1.mp4")
    ff("-i", clock, "-vf", "scale=128:72", "-c:a", "aac", tmp_path / "clip2.mp4")
    ctx = _voice(tmp_path, tmp_path / "clip1.mp4", tmp_path / "clip2.mp4", ingest__clips="clip*.mp4")
    t, starts = _clicks(ctx.w("voice.wav")), [c["t0"] for c in read_artifact(ctx.w("ingest.json"), "ingest")["clips"]]
    first, second = t[t < starts[1] - 0.05], t[t >= starts[1] - 0.05] - starts[1]
    assert len(first) >= SECONDS - 2 and len(second) == SECONDS
    assert max(np.abs(x - np.round(x)).max() for x in (first, second)) < 0.03
    joined = read_artifact(ctx.w("ingest.json"), "ingest")["main"]  # what the studio plays has it in step too
    ff("-i", joined, "-map", "0:a:0", "-ac", 1, "-ar", 48000, "-c:a", "pcm_f32le", tmp_path / "joined.wav")
    t = _clicks(tmp_path / "joined.wav")
    assert np.abs(t[t < starts[1] - 0.05] - np.round(t[t < starts[1] - 0.05])).max() < 0.045


@pytest.mark.parametrize("fault", [_late, _gap], ids=["starts late", "has a gap"])
def test_a_second_camera_is_lined_up_by_its_pictures(tmp_path, clock, fault):
    """Its sound is only used to find where it lies; the pictures count from the start of its file."""
    ff("-i", clock, "-c:v", "copy", "-c:a", "aac", tmp_path / "main.mp4")
    fault(clock, tmp_path / "cam.mp4")
    ctx = _voice(tmp_path, tmp_path / "main.mp4", tmp_path / "cam.mp4", ingest__cam="cam*", ingest__main="main*")
    assert read_artifact(ctx.w("ingest.json"), "ingest")["offsets"]["cam"] == pytest.approx(0, abs=0.03)


def test_the_storyboard_hears_and_plays_it_in_step(tmp_path, clock):
    from rushes.storyboard.read import voice_files

    _both(clock, tmp_path / "talk.mp4")
    for wav in voice_files({"path": str(tmp_path / "talk.mp4"), "dir": str(tmp_path / "look")}):
        assert np.abs(_off(wav)).max() < 0.03


def test_the_footage_log_dates_its_words_by_the_picture(tmp_path, clock, monkeypatch):
    from rushes import footage_log
    from rushes.stages import transcribe

    class Heard(Exception):
        pass

    def listen(ctx: Ctx) -> None:
        raise Heard(_off(ctx.w("voice.wav")))

    _both(clock, tmp_path / "talk.mp4")
    monkeypatch.setattr(transcribe, "transcribe", listen)
    with pytest.raises(Heard) as e:
        footage_log.transcript(tmp_path / "talk.mp4", tmp_path / "log", load("talking-head", hardware="cpu"), True)
    assert np.abs(e.value.args[0]).max() < 0.03


def test_the_wave_in_the_studio_stands_over_its_picture(tmp_path, clock):
    from rushes.serve.media import _base_peaks

    _late(clock, tmp_path / "talk.mp4")
    whole = _base_peaks(tmp_path / "talk.mp4", "talk.mp4", {}, 0)
    assert whole["duration"] == pytest.approx(SECONDS, abs=0.1)


def test_a_short_look_into_a_recording_hears_the_right_moment(tmp_path, clock):
    from rushes import sync_probe

    _late(clock, tmp_path / "talk.mp4")
    x = sync_probe._audio(tmp_path / "talk.mp4", 0.0, 4.0, media.mono_args(tmp_path / "talk.mp4"))
    first = int(np.argmax(np.abs(x) > 0.2)) / sync_probe.SR
    assert first == pytest.approx(1.0, abs=0.03)


@pytest.mark.parametrize("ext", ["mts", "mp4", "mkv"])
def test_a_clip_whose_picture_starts_late_stays_in_step_among_clips_of_another_shape(tmp_path, clock, ext):
    ff("-t", 4, "-i", clock, "-vf", "scale=128:72", "-c:a", "aac", tmp_path / "a.mp4")
    _late_picture(clock, tmp_path / f"b.{ext}")
    ctx = _voice(tmp_path, tmp_path / "a.mp4", tmp_path / f"b.{ext}", ingest__clips="*")
    info = read_artifact(ctx.w("ingest.json"), "ingest")
    t = _flashes(Path(info["main"])) - info["clips"][1]["t0"]
    off = t[(t > 1.5) & (t < SECONDS - 1)]
    assert len(off) > 15 and np.abs(off - np.round(off)).max() < 0.045


def test_a_camcorders_file_keeps_the_microphone_that_was_chosen(tmp_path, clock):
    """It is copied like a joined take is, and that has no sound but its own."""
    _late_picture(clock, tmp_path / "a.mts")
    ff("-i", clock, "-vn", "-af", "volume=0.5", "-c:a", "pcm_s16le", tmp_path / "mic.wav")
    ctx = _voice(tmp_path, tmp_path / "a.mts", tmp_path / "mic.wav", ingest__audio="mic*")
    x, mic = (sf.read(f, dtype="float32")[0] for f in (ctx.w("voice.wav"), tmp_path / "mic.wav"))
    assert len(x) == len(mic) and np.abs(x - mic).max() < 1e-4
    assert read_artifact(ctx.w("ingest.json"), "ingest")["offsets"]["main"] == pytest.approx(0, abs=0.03)


def test_the_uncompressed_sound_of_a_camcorder_fits_into_the_copy():
    """Matroska has no name for it."""
    from rushes.stages.ingest import _sound_for

    pr = lambda name: {"streams": [{"codec_type": "audio", "codec_name": name}]}  # noqa: E731
    assert _sound_for(Path("a.mkv"), pr("pcm_bluray")) == ["-c:a", "pcm_s24le"]
    assert _sound_for(Path("a.mkv"), pr("ac3")) == [] == _sound_for(Path("a.mts"), pr("pcm_bluray"))


def test_a_copied_recording_goes_by_its_own_name(tmp_path, clock):
    """And two recordings that differ in nothing but large letters are two copies."""
    from rushes.serve.app import _sources
    from rushes.storyboard.pins import places

    _late_picture(clock, tmp_path / "a.mts")
    shutil.copy(tmp_path / "a.mts", tmp_path / "a.MTS")
    if len(list(tmp_path.glob("a.*"))) < 2:
        pytest.skip("this disk takes both names for one")
    ctx = _voice(tmp_path, tmp_path / "a.mts", tmp_path / "a.MTS", ingest__main="a.mts", ingest__cam="a.MTS")
    info = read_artifact(ctx.w("ingest.json"), "ingest")
    assert info["main"] != info["cam"] or info["cam"] is None
    names = ["a.mts"] + (["a.MTS"] if info["cam"] else [])
    assert set(names) <= set(places(info)) and sorted(info["copied"].values()) == sorted(names)
    rows = {r["file"]: r["role"] for r in _sources(sorted(ctx.take.iterdir()), ctx.w("ingest.json"))}
    assert rows["a.mts"] == "main"


def _apart(master: Path, recorded: Path, edl: dict) -> list[float]:
    """How much later than its picture the sound of every piece of the finished film is, by the film's own recording."""
    from scipy.signal import correlate

    def sound(f: Path, t0: float, seconds: float) -> np.ndarray:
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{t0:.4f}",
            "-t",
            f"{seconds:.4f}",
            "-i",
            str(f),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
        ]
        return np.frombuffer(subprocess.run([*cmd, "-f", "f32le", "-"], capture_output=True, check=True).stdout, np.float32)

    lead, found = float(edl.get("lead_pad_s") or 0.0), []
    for p in edl["pieces"]:
        for t in np.arange(p["src0"], p["src1"] - 1.5, 0.75):
            heard = sound(master, lead + p["out0"] + t - p["src0"], 1.5)
            meant = sound(recorded, max(0.0, t - 1.5), 4.5)
            fits = correlate(meant, heard, "valid")
            power = np.concatenate([[0.0], np.cumsum(meant.astype(np.float64) ** 2)])
            level = np.sqrt(np.maximum(power[len(heard) :] - power[: -len(heard)], 0)) * np.linalg.norm(heard) + 1e-9
            k = int(np.argmax(fits / level))
            if (fits / level)[k] > 0.7:  # not where the gap is
                found.append(min(1.5, t) - k / 16000)
    return found


def _flashes(rush: Path) -> np.ndarray:
    """When the picture of a file lights up, read alone, as every step reads it."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(rush), "-map", "0:v:0", "-vf", "fps=100:start_time=0,scale=1:1,format=gray"]
    x = np.frombuffer(subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout, np.uint8).astype(int)
    return (np.flatnonzero(np.diff(x) > 60) + 1) / 100


@pytest.mark.parametrize("role", ["main", "clips", "cam"])
def test_a_picture_that_starts_late_is_read_at_its_time(tmp_path, clock, role):
    """Of a camcorder's file ffmpeg counts a picture that is read alone from the first one."""
    _late_picture(clock, tmp_path / "a.mts")
    more, settings_ = [], {}
    if role == "clips":
        shutil.copy(tmp_path / "a.mts", tmp_path / "b.mts")
        more, settings_ = [tmp_path / "b.mts"], {"ingest__clips": "*.mts"}
    if role == "cam":
        ff("-i", clock, "-c:v", "copy", "-c:a", "aac", tmp_path / "main.mp4")
        more, settings_ = [tmp_path / "main.mp4"], {"ingest__cam": "a*", "ingest__main": "main*"}
    info = read_artifact(_voice(tmp_path, tmp_path / "a.mts", *more, **settings_).w("ingest.json"), "ingest")
    t = _flashes(Path(info["cam" if role == "cam" else "main"])) - (info["offsets"]["cam"] if role == "cam" else 0)
    off = t[(t > 2) & (t < SECONDS - 1)]
    assert len(off) > 15 and np.abs(off - np.round(off)).max() < 0.045
    assert np.abs(_off(tmp_path / "run/work/voice.wav")[:20]).max() < 0.045


FILMS = {
    "sound that starts late": (_late, "mp4"),
    "sound with a gap": (_gap, "mkv"),
    "a camcorder's sound with both": (_both, "mts"),
    "a camcorder's picture that starts late": (_late_picture, "mts"),
    "a picture that starts late": (_late_picture, "mp4"),
}


@pytest.mark.e2e
@pytest.mark.parametrize("name", FILMS)
def test_the_finished_film_is_in_step(tmp_path, film, name):  # noqa: F811
    fault, ext = FILMS[name]
    small = tmp_path / "small.mkv"
    ff("-i", film, "-vf", "fps=25", "-c:v", "libx264", "-preset", "ultrafast", "-crf", 10, "-g", 25, "-c:a", "copy", small)
    take = tmp_path / "take"
    take.mkdir()
    fault(small, take / f"take.{ext}")
    for f in take.iterdir():
        if f.name != f"take.{ext}":
            f.unlink()
    (take / "transcript.json").write_text(json.dumps({"words": SPOKEN}), encoding="utf-8")
    env = _run(take, tmp_path / "out")
    assert env["ok"], env["error"]
    edl = read_artifact(tmp_path / "out/work/edl.json", "edl")
    master = tmp_path / "out/out/master.mp4"
    assert [t for t in _ticks(master, edl, 12) if abs(t - round(t)) > 0.05] == []
    apart = _apart(master, film, edl)
    assert len(apart) >= 3 and max(map(abs, apart)) < 0.045, apart


def test_a_file_whose_packets_carry_no_times_is_taken_as_it_is():
    line = "[x] n:0 pts:NOPTS pts_time:NOPTS fmt:fltp channels:1 rate:48000 nb_samples:1024 x"
    assert media.read_clock([line] * 9) == media.Clock()
    assert media.read_clock(["nothing of it"]) == media.Clock()


def test_the_lips_of_joined_clips_are_compared_with_the_voice_that_is_in_step(tmp_path, clock, monkeypatch):
    from rushes import sync_probe
    from rushes.stages import ingest as I

    heard = []
    monkeypatch.setattr(sync_probe, "measure", lambda rush, voice=None, **_: heard.append(voice) or {"windows": []})
    monkeypatch.setattr("rushes.models.model_path", lambda _id: tmp_path / "model")
    monkeypatch.setattr(I, "_inputs", lambda _ctx: [])
    for name in ("clip1.mp4", "clip2.mp4"):
        ff("-t", 3, "-i", clock, "-c:v", "copy", "-c:a", "aac", tmp_path / name)
    ctx = _voice(tmp_path, tmp_path / "clip1.mp4", tmp_path / "clip2.mp4", ingest__clips="clip*")
    assert heard == [ctx.w("voice.wav")]
