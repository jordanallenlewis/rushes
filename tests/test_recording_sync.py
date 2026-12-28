"""The final check holds the finished video against the person's own recording (#1145): measured, not taken from the plan."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import recording_sync as sync

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4"
FPS = 30
PIECES = [
    {"src0": 1.0, "src1": 7.0, "out0": 0.0, "out1": 6.0, "f0": 0, "f1": 180},
    {"src0": 10.0, "src1": 18.0, "out0": 6.0, "out1": 14.0, "f0": 180, "f1": 420},
]


def film(path: Path, spans: list[tuple[float, float]], sound: float = 0.0, picture: float = 0.0, more: str = "anull") -> Path:
    """Spoken words of the sample take under somebody who moves now and then. ``sound``, ``picture``: seconds each is late."""
    rng = np.random.default_rng(7)
    x = np.cumsum(np.where(rng.random(24 * FPS) < 0.2, rng.integers(-9, 10, 24 * FPS), 0)) % 120
    frames = np.full((len(x), 90, 160), 60, np.uint8)
    for k, at in enumerate(x):
        frames[k, 30:60, at : at + 40] = 200
    at = [max(0, round((a - picture) * FPS)) + k for a, b in spans for k in range(round((b - a) * FPS))]
    cuts = "".join(
        f"[1:a]atrim={a - sound if a > sound else 0}:{b - sound},asetpts=PTS-STARTPTS,adelay={max(0, sound - a) * 1000}:all=1[a{k}];"
        for k, (a, b) in enumerate(spans)
    )
    graph = cuts + "".join(f"[a{k}]" for k in range(len(spans))) + f"concat=n={len(spans)}:v=0:a=1,{more}[a]"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "160x90", "-r", str(FPS), "-i", "-"]
    cmd += ["-i", str(SAMPLE), "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, "-c:a", "aac", str(path)], input=frames[at].tobytes(), check=True)
    return path


@pytest.fixture(scope="module")
def own(tmp_path_factory) -> Path:
    return film(tmp_path_factory.mktemp("own") / "take.mp4", [(0, 24)])


KEPT = [(1.0, 7.0), (10.0, 18.0)]


def measured(master: Path, own: Path, **ing) -> dict:
    return sync.measure(master, FPS, 0.0, PIECES, {"main": str(own), **ing}, own.parent)


@pytest.mark.parametrize(("sound", "picture"), [(0, 0), (0.4, 0), (-0.8, 0), (0, 0.5), (0.1, 0)])
def test_a_moved_sound_or_picture_is_measured(tmp_path, own, sound, picture):
    # louder, brighter and with a low hum under it: a finish, and music, change nothing
    got = measured(film(tmp_path / "m.mp4", KEPT, sound, picture, "treble=g=6,volume=1.6"), own)
    assert got["sounds_measured"] == len(got["places"]) >= 2 and got["pictures_measured"] >= 2
    for row in got["places"]:
        assert row["sound_ms"] == pytest.approx(1000 * sound, abs=2)
        assert row["picture_ms"] is None or row["picture_ms"] == pytest.approx(1000 * picture, abs=34)
    assert bool(got["wrong"]) == bool(sound or picture)


def test_what_cannot_be_heard_or_seen_is_not_judged(tmp_path, own):
    still = tmp_path / "still.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=160x90:r=30:d=14", "-f", "lavfi"]
    subprocess.run([*cmd, "-i", "anullsrc=r=48000", "-t", "14", str(still)], check=True)
    assert measured(still, own)["status"] == "not checked"
    assert measured(own, own.with_name("gone.mp4"))["status"] == "not checked"
    tone = tmp_path / "tone.mp4"  # it fits everywhere: nothing says where it belongs
    subprocess.run([*cmd, "-i", "sine=300:r=48000", "-t", "14", str(tone)], check=True)
    assert not measured(tone, own)["wrong"]


def test_a_hole_in_the_recording_is_no_false_alarm(tmp_path, own):
    """The recording is read by its own time stamps: small holes in front of a place must not move what is found there."""
    holes = "aselect='not(between(t,3,3.06)+between(t,9,9.05)+between(t,12,12.06))'"
    whole = tmp_path / "take.mkv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(own), "-map", "0", "-c:v", "copy", "-af", holes, "-c:a", "pcm_s16le"]
    subprocess.run([*cmd, str(whole)], check=True)
    got = measured(film(tmp_path / "m.mp4", KEPT), whole)
    assert got["sounds_measured"] >= 2 and not got["wrong"]
    assert all(abs(r["sound_ms"]) < 3 for r in got["places"] if r["sound_ms"] is not None)


@pytest.mark.parametrize("stamps", ["TS+(0.03*(2*random(0)-1))/TB", "floor(TS*TB/0.064)*0.064/TB", "TS*1.001"])
def test_uneven_stamps_do_not_blind_the_check(tmp_path, own, stamps):
    """A recorder that stamps its sound unevenly, or whose clock runs a little fast: a moved film is still found."""
    uneven = tmp_path / "take.mkv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(own), "-map", "0", "-c", "copy", "-bsf:a", f"setts=ts='{stamps}'"]
    subprocess.run([*cmd, str(uneven)], check=True)
    good, bad = (measured(film(tmp_path / f"{by}.mp4", KEPT, by), uneven) for by in (0.0, 0.2))
    assert good["sounds_measured"] >= 2 and not good["wrong"], good
    assert bad["sounds_measured"] >= 2 and bad["wrong"]


def test_one_chance_likeness_is_no_moved_picture(tmp_path, own, monkeypatch):
    rows = [{"picture_ms": x} for x in (-1700.0, -200.0, 0.0)]
    assert sync._confirmed(rows[:2], 67) == []
    assert sync._confirmed([{"picture_ms": 500.0}, *rows[:1], {"picture_ms": 533.0}], 67) == [
        {"picture_ms": 500.0},
        {"picture_ms": 533.0},
    ]
    # the whole way: a film whose picture stands still but for one graphic, over a screen that changes once
    screen, video = tmp_path / "take.mp4", tmp_path / "m.mp4"
    box = "drawbox=c=white:t=fill:w=60:h=40:enable='gte(t,{})'"
    for path, at in ((screen, (3.5, 12.4)), (video, (3.9, 10.1))):
        vf = ",".join(box.format(t).replace("w=60", f"w={60 + 50 * k}") for k, t in enumerate(at))
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=30:d=24", "-f", "lavfi"]
        subprocess.run([*cmd, "-i", "anullsrc=r=48000", "-t", "24", "-vf", vf, str(path)], check=True)
    assert not measured(video, screen)["wrong"]


def test_the_files_behind_the_take_are_asked(tmp_path):
    ing = {
        "main": "/x/work/clips/joined.mp4", "clip_files": ["/gone/a.mp4", "/gone/b.mp4"], "video_delays": {},
        "clips": [{"file": "a.mp4", "t0": 0.0, "t1": 5.0}, {"file": "b.mp4", "t0": 5.0, "t1": 9.0}],
    }  # fmt: skip
    assert sync.own_file(ing, tmp_path, 6.5, "sound") == (tmp_path / "b.mp4", 1.5)
    assert sync.own_file(ing, tmp_path, 9.5, "sound") is None
    apart = {"main": "/x/cam.mp4", "audio_file": "/x/mic.wav", "offsets": {"main": 0.25}}
    assert sync.own_file(apart, tmp_path, 2.0, "sound") == (Path("/x/mic.wav"), 2.0)
    assert sync.own_file(apart, tmp_path, 2.0, "main") == (Path("/x/cam.mp4"), 2.25)


def test_the_places_keep_away_from_the_ends_of_a_part():
    rows = sync.places([*PIECES, {"src0": 20.0, "src1": 21.0, "out0": 14.0, "out1": 15.0, "f0": 420, "f1": 450}])
    assert len(rows) == 2 and rows[0][1] >= 1.1 and rows[-1][1] + rows[-1][2] <= 17.9
    assert sync._spread(list(range(50)), 6)[0] == 0 and sync._spread(list(range(50)), 6)[-1] == 49


def test_the_final_check_fails_a_film_out_of_step(tmp_path, own):
    from rushes.stages import qa

    def gate(master: Path) -> qa.QARun:
        r = SimpleNamespace(gates={}, info={}, master=master, fps=FPS, edl={"pieces": PIECES, "out_fps": FPS}, master_json={})
        r.ctx, r.art = SimpleNamespace(take=own.parent), lambda *_a: {"main": str(own)}
        qa.recording_sync_gate(r)
        return r

    assert gate(film(tmp_path / "good.mp4", KEPT)).gates == {"recording_sync": True}
    bad = gate(film(tmp_path / "bad.mp4", KEPT, 0.4))
    assert bad.gates == {"recording_sync": False} and bad.info["recording_sync"]["wrong"]
    assert qa.recording_sync_gate in qa.GATE_FAMILIES


@pytest.mark.e2e
def test_sound_that_starts_late_is_in_step_in_the_finished_film(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    words = json.loads((SAMPLE.parent / "transcript.json").read_text(encoding="utf-8"))
    words["words"] = [w for w in words["words"] if w["t1"] < 14]
    (take / "transcript.json").write_text(json.dumps(words), encoding="utf-8")
    # the first 0.8 s of the sound were not recorded: its track starts later than the picture
    cmd = ["ffmpeg", "-v", "error", "-y", "-t", "15", "-i", str(SAMPLE), "-ss", "0.8", "-t", "14.2", "-i", str(SAMPLE)]
    cmd += ["-filter_complex", "[1:a]asetpts=PTS+0.8/TB[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac"]
    subprocess.run([*cmd, str(take / "take.mp4")], check=True)
    out = tmp_path / "out"
    args = ["run", str(take), "--profile", "gameplay", "--to", "qa", "--out", str(out), "--json"]
    assert main(args) == 0, capsys.readouterr().out
    got = json.loads((out / "out" / "qa.json").read_text())["info"]["recording_sync"]
    assert got["sounds_measured"] >= 2 and not got["wrong"]
    assert all(abs(r["sound_ms"]) < 5 for r in got["places"] if r["sound_ms"] is not None)
