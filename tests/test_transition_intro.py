"""An intro inside the edit and dissolves at the cuts, together in a finished video (rushes#394): the intro plays between
two pieces, so there is no cut there to blend, whoever asks for one."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from rushes import review_pack
from rushes.artifacts import read_artifact, write_artifact
from rushes.cli import main
from rushes.media import count_frames

from .conftest import atomic_ffmpeg, has_ffmpeg

pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")]
QUICK = ["thumbnails", "shorts", "package", "qa"]  # not looked at here


def _red_share(video: Path, frame: int) -> float:
    """How red one frame is on average, 0 to 1 (the intro clip is plain red)."""
    r, g, b = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select=eq(n\\,{frame}),scale=1:1:flags=area", "-frames:v", "1",
         "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True,
    ).stdout[:3]  # fmt: skip
    return r / max(1, r + g + b)


def test_a_video_with_an_intro_and_dissolves_is_finished(sample_take, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    intro = atomic_ffmpeg(
        tmp_path / "intro.mp4", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=30:d=1", "-f", "lavfi", "-i", "sine=440:d=1",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
    )  # fmt: skip
    (tmp_path / "house.toml").write_text(
        f'extends = "talking-head"\n[render]\nintro = "{intro.as_posix()}"\nwidth = 320\nheight = 180\n'
        f'[transitions]\ncut = {{ style = "dissolve" }}\n[stages]\nskip = {json.dumps(QUICK)}\n'
    )
    out = tmp_path / "out"
    run = ["run", str(sample_take), "--profile", str(tmp_path / "house.toml"), "--hardware", "cpu", "--out", str(out), "--json"]

    def finished() -> tuple[dict, dict, dict]:
        rc = main(run)
        assert rc == 0, capsys.readouterr().out[-800:]
        capsys.readouterr()
        docs = [read_artifact(out / "work" / f"{n}.json", n) for n in ("edl", "moves")]
        return docs[0], docs[1], json.loads((out / "out" / "master.json").read_text())

    edl, moves, master = finished()
    a, b = edl["intro"]["at_frame"], edl["intro"]["at_frame"] + edl["intro"]["frames"]
    behind = next(p for p in edl["pieces"] if p["f0"] == b)
    assert edl["intro"]["place"] == "after_hook" and master["timeline_intro_frames"] == 30
    assert count_frames(out / "out" / "master.mp4") == master["frames"]
    assert _red_share(out / "out" / "master.mp4", (a + b) // 2 + master["intro_frames"]) > 0.9  # the intro is there, whole
    drawn = {d["f"] for d in moves["dissolves"]}
    assert drawn and b not in drawn  # the other cuts are blended, this place is not
    assert "intro" in next(c["exempt"] for c in moves["cuts"] if c["f"] == b)
    pack = review_pack.build(out, take=sample_take)
    assert behind["out0"] not in {t["out"] for t in pack["transitions"] if t["join"] in ("cut", "chapter")}

    # an answer that an older review took for this place stops nothing either
    entry = {"join": "cut", "t": round(behind["src0"], 3), "rush": "main", "style": "dissolve", "duration_s": 0.5}
    write_artifact(sample_take / "edits.json", "edits", {"schema": "rushes.edits/2", "transitions": [entry]})
    _edl, moves, again = finished()
    assert b not in {d["f"] for d in moves["dissolves"]} and again["frames"] == master["frames"]
