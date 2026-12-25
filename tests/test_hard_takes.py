"""The recordings people really have, each made here and taken through the whole edit: silence, one word, noise, music, two
languages, one picture a second and 240, upright, odd and tiny pictures, turned pictures, 10 bits, HDR, sound that is
missing, shorter or longer. The picture is a clock (the grey patch in its middle says the second it was filmed in), so the finished film
shows by itself whether every picture still stands with its sound. And a run that is killed at every step ends the same."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from rushes.artifacts import read_artifact
from rushes.cli import call

from .conftest import SAMPLE

pytestmark = [pytest.mark.e2e, pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")]
SECONDS = 12
STEP = 15  # grey levels from one second to the next
SPOKEN = [w for w in json.loads((SAMPLE / "transcript.json").read_text(encoding="utf-8"))["words"] if w["t1"] < SECONDS]
H264 = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p"]
H265 = ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"]
PQ = ["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "smpte2084"]
HLG = ["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67"]
MUSIC = "aevalsrc='0.2*sin(2*PI*220*t)*exp(-3*mod(t,0.5))+0.15*sin(2*PI*330*t)*exp(-2*mod(t,1))':s=48000"
# as many words as are spoken, with the sentences ending where the speaker's do
TWO = (
    "Hallo und willkommen zu dieser Aufnahme. Heute zeige ich größere Bilder und warum sie auf Straßen immer so schön aussehen. "
    "And then we go on in English from here."
)


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="session")
def film(tmp_path_factory) -> Path:
    """Twelve seconds of the sample take's voice under a picture that is the clock."""
    f = tmp_path_factory.mktemp("clock") / "clock.mkv"
    clock = (
        f"testsrc2=s=320x180:r=240:d={SECONDS}[scene];nullsrc=s=160x80:r=240:d={SECONDS},format=gray,"
        f"geq=lum='30+{STEP}*floor(T)',format=yuv420p[clock];[scene][clock]overlay=80:50"
    )
    ff("-f", "lavfi", "-i", clock, "-t", SECONDS, "-i", SAMPLE / "take.mp4", "-map", "0:v", "-map", "1:a", "-r", 240,
       "-c:v", "libx264", "-preset", "ultrafast", "-crf", "1", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", f)  # fmt: skip
    return f


def _picture(vf: str, *encode: str):
    return lambda film, dst: ff("-i", film, "-vf", vf, *(encode or H264), "-c:a", "aac", dst)


def _sound(source: str):
    return lambda film, dst: ff("-i", film, "-f", "lavfi", "-t", SECONDS, "-i", source, "-map", "0:v", "-map", "1:a", "-vf", "fps=30",
                                *H264, "-c:a", "aac", dst)  # fmt: skip


def _turned(back: int, undo: str = ""):
    """A camera held another way: the pictures lie, and the file says by how many degrees to turn them ``back``."""

    def make(film: Path, dst: Path) -> None:
        lying = dst.with_name(".lying.mp4")
        ff("-i", film, "-vf", f"fps=30{undo}", *H264, "-c:a", "aac", lying)
        ff("-display_rotation", back, "-i", lying, "-c", "copy", dst)
        lying.unlink()

    return make


def _short_sound(film: Path, dst: Path) -> None:
    ff("-i", film, "-vf", "fps=30", *H264, "-af", "atrim=0:9", "-c:a", "aac", dst)


def _long_sound(film: Path, dst: Path) -> None:
    ff("-t", 9, "-i", film, "-i", film, "-map", "0:v", "-map", "1:a", "-vf", "fps=30", *H264, "-c:a", "aac", dst)


def _one_word(film: Path, dst: Path) -> None:
    quiet = f"volume=0:enable='gt(t,{SPOKEN[0]['t1'] + 0.1})'"
    ff("-i", film, "-vf", "fps=30", *H264, "-af", quiet, "-c:a", "aac", dst)


def _written(text: str) -> list[dict]:
    return [{**w, "w": t} for w, t in zip(SPOKEN, text.split())]


# name: (how it is made, what the transcript beside it says: None = none, the settings, (width / height) of the film)
WIDE = 16 / 9
TAKES = {
    "an ordinary recording": (_picture("fps=30"), SPOKEN, [], WIDE),
    "silence": (_sound("anullsrc=r=48000:cl=mono"), None, [], WIDE),
    "no sound track": (lambda film, dst: ff("-i", film, "-vf", "fps=30", *H264, "-an", dst), None, [], WIDE),
    "noise": (_sound("anoisesrc=c=pink:a=0.1:r=48000"), None, ["transcribe.engine=none"], WIDE),
    "music": (_sound(MUSIC), None, ["transcribe.engine=none"], WIDE),
    "a talk nobody transcribed": (_picture("fps=30"), None, ["transcribe.engine=none"], WIDE),
    "a single word": (_one_word, [SPOKEN[0] | {"w": "Hello."}], [], WIDE),
    "two languages": (_picture("fps=30"), _written(TWO), [], WIDE),
    "1 picture a second": (_picture("fps=1"), SPOKEN, [], WIDE),
    "240 pictures a second": (_picture("fps=240"), SPOKEN, [], WIDE),
    "a changing rate": (_picture("fps=30,select='if(lt(t,5),1,not(mod(n,3)))'", "-fps_mode", "vfr", *H264), SPOKEN, [], WIDE),
    "upright": (_picture("fps=30,scale=180:320"), SPOKEN, ["render.width=1080", "render.height=1920"], 9 / 16),
    "an odd size": (_picture("fps=30,scale=322:182,crop=321:181", "-c:v", "ffv1", "-pix_fmt", "yuv444p"), SPOKEN, [], WIDE),
    "a tiny picture": (_picture("fps=30,scale=96:54"), SPOKEN, [], WIDE),
    "a picture on its side": (_turned(90, ",transpose=1"), SPOKEN, [], WIDE),
    "a picture upside down": (_turned(180, ",hflip,vflip"), SPOKEN, [], WIDE),
    "a picture turned by an odd angle": (_turned(45), SPOKEN, [], WIDE),
    "10 bits": (_picture("fps=30", *H265), SPOKEN, [], WIDE),
    "HDR of a phone": (_picture("fps=30", *H265, *HLG), SPOKEN, [], WIDE),
    "HDR of a camera": (_picture("fps=30", *H265, *PQ), SPOKEN, [], WIDE),
    "sound that ends early": (_short_sound, SPOKEN, [], WIDE),
    "sound that runs on": (_long_sound, SPOKEN, [], WIDE),
}
EXT = {"an odd size": "mkv", "10 bits": "mov", "HDR of a phone": "mov", "HDR of a camera": "mov"}


def _run(take: Path, out: Path, *settings: str) -> dict:
    sets = [x for s in ("moves.style=off", "captions.burn=false", *settings) for x in ("--set", s)]
    env, _ = call(
        [
            "run",
            str(take),
            "--profile",
            "talking-head",
            "--hardware",
            "cpu",
            "--no-report",
            "--out",
            str(out),
            "--to",
            "qa",
            *sets,
        ]
    )
    return env


def _clock(master: Path) -> tuple[np.ndarray, float]:
    """The grey level in the middle of every picture of the film, and its rate."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(master),
        "-vf",
        "crop=iw/8:ih/8,scale=1:1:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    grey = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).astype(float)
    ask = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=r_frame_rate",
        "-of",
        "csv=p=0",
        str(master),
    ]
    return grey, float(Fraction(subprocess.run(ask, capture_output=True, text=True, check=True).stdout.strip().strip(",")))


def _looks(file: Path, at: float) -> np.ndarray:
    """A small grey copy of the picture ``at`` seconds, as a player shows it."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{at:.4f}",
        "-i",
        str(file),
        "-vf",
        "scale=64:36:flags=area,format=gray",
        "-frames:v",
        "1",
    ]
    out = subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, np.uint8).reshape(36, 64).astype(float)


def _ticks(film: Path, edl: dict, seconds: float) -> list[float]:
    """Where in the recording (seconds) the picture of the film goes from one second to the next."""
    grey, fps = _clock(film)
    lead = round(float(edl.get("lead_pad_s") or 0.0) * fps)
    at, level = [], []
    for p in edl["pieces"]:
        for k in range(p["f1"] - p["f0"]):
            if p["f0"] + k + lead < len(grey) and p["src0"] + k / fps < seconds:
                at.append(p["src0"] + k / fps)
                level.append(grey[p["f0"] + k + lead])
    return [b for a, b, x, y in zip(at, at[1:], level, level[1:]) if y - x > STEP / 2 and b - a < 0.5]


@pytest.mark.parametrize("name", TAKES)
def test_a_recording_is_finished_with_picture_and_sound_together(tmp_path, film, name):
    make, words, settings, shape = TAKES[name]
    take = tmp_path / "take"
    take.mkdir()
    make(film, take / f"take.{EXT.get(name, 'mp4')}")
    if words is not None:
        (take / "transcript.json").write_text(json.dumps({"words": words}), encoding="utf-8")
    env = _run(take, tmp_path / "out", *settings)
    assert env["ok"], env["error"]
    edl = read_artifact(tmp_path / "out/work/edl.json", "edl")
    master = tmp_path / "out/out/master.mp4"
    ask = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height,duration,color_transfer",
        "-of",
        "json",
        str(master),
    ]
    streams = {s["codec_type"]: s for s in json.loads(subprocess.run(ask, capture_output=True, text=True).stdout)["streams"]}
    v, a = streams["video"], streams["audio"]
    assert v["width"] / v["height"] == pytest.approx(shape, rel=0.03) and v["width"] % 2 == v["height"] % 2 == 0
    assert float(v["duration"]) == pytest.approx(float(a["duration"]), abs=0.1)
    seen = 9 if name == "sound that runs on" else SECONDS  # behind it the last picture is held
    ticks = _ticks(master, edl, seen)
    assert len(ticks) >= (1 if name == "a single word" else 3), ticks
    slack = 0.05 if name != "a changing rate" else 0.1
    assert [t for t in ticks if abs(t - round(t)) > slack] == []
    if shape == WIDE and "odd angle" not in name:  # the right way up, with nothing cut off
        p, fps = edl["pieces"][0], _clock(master)[1]
        lead = float(edl.get("lead_pad_s") or 0.0)
        shown = _looks(master, lead + (p["f0"] + 0.6 * fps) / fps)
        meant = _looks(film, p["src0"] + 0.6)
        assert np.corrcoef(shown.ravel(), meant.ravel())[0, 1] > 0.8 > np.corrcoef(shown[::-1, ::-1].ravel(), meant.ravel())[0, 1]
    if name in ("an ordinary recording", "10 bits"):  # the greys are what the camera saw
        grey = _clock(master)[0]
        assert min(abs(np.median(grey[len(grey) // 2 :]) - (30 + STEP * k)) for k in range(SECONDS)) <= 3
    curve = streams["video"].get("color_transfer")  # a player reads the picture by it
    if name.startswith("HDR"):
        assert curve == {"HDR of a phone": "arib-std-b67", "HDR of a camera": "smpte2084"}[name]
    else:
        assert curve in ("bt709", "smpte170m", None)
    if name == "two languages":
        captions = "".join(f.read_text(encoding="utf-8") for f in (tmp_path / "out").rglob("*.srt"))
        for word in ("größere", "Straßen", "English"):
            assert word in captions


@pytest.mark.skipif(sys.platform == "win32", reason="ends a whole process group, as a power cut would")
def test_a_run_killed_at_every_step_ends_with_the_same_film(tmp_path, film):
    take = tmp_path / "take"
    take.mkdir()
    TAKES["an ordinary recording"][0](film, take / "take.mp4")
    (take / "transcript.json").write_text(json.dumps({"words": SPOKEN}), encoding="utf-8")
    base = [
        sys.executable,
        "-m",
        "rushes",
        "run",
        str(take),
        "--profile",
        "talking-head",
        "--hardware",
        "cpu",
        "--no-report",
    ]

    def started(events: Path) -> list[str]:
        said = [json.loads(x) for x in events.read_text().splitlines() if x.endswith("}")] if events.exists() else []
        return [e["stage"] for e in said if e.get("type") == "start" and e.get("stage")]

    def finish(out: str) -> list[str]:
        cmd = [*base, "--out", str(tmp_path / out), "--json", "--events", str(tmp_path / f"{out}.ndjson")]
        done = subprocess.run(cmd, capture_output=True, text=True)
        assert json.loads(done.stdout)["ok"], done.stdout
        return started(tmp_path / f"{out}.ndjson")

    def killed_at(step: str) -> bool:
        events = tmp_path / f"at-{step}.ndjson"
        run = subprocess.Popen([*base, "--out", str(tmp_path / "out"), "--events", str(events)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)  # fmt: skip
        until = time.monotonic() + 120
        while run.poll() is None and time.monotonic() < until:
            if step in started(events):
                time.sleep(0.1)
                os.killpg(run.pid, signal.SIGKILL)
                run.wait()
                return True
            time.sleep(0.02)
        run.wait()
        return False

    steps = finish("whole")
    assert len(steps) >= 15 and {"ingest", "cut", "render", "qa"} <= set(steps)
    stopped = [step for step in steps if killed_at(step)]
    # a step that needs no more time than the kill is done before it comes
    assert len(stopped) >= len(steps) - 2, set(steps) - set(stopped)
    for half in (tmp_path / "out").rglob(".*.tmp"):  # as if the computer had been off for a while
        os.utime(half, (time.time() - 7200,) * 2)
    finish("out")
    frames = lambda out: (
        subprocess.run(  # noqa: E731
            ["ffmpeg", "-v", "error", "-i", str(tmp_path / out / "out/master.mp4"), "-f", "framemd5", "-"], capture_output=True
        ).stdout
    )
    assert frames("out") == frames("whole") != b""
    left = [p.name for p in (tmp_path / "out").rglob("*") if p.suffix in (".tmp", ".partial", ".old")]
    assert left == []
