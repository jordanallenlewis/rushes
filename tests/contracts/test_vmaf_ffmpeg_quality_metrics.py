"""Layer-1 contract: VMAF is ffmpeg's libvmaf filter, run as components/registry.yaml states (DESIGN 8.3).
ffmpeg-quality-metrics is not called.

libvmaf takes the distorted picture first and the reference second, and pairs frames by timestamp. The mezzanine
pieces are Matroska (millisecond timestamps), the master is MP4, so both sides are restamped by frame number."""

from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from rushes import contracts, mezzanine
from rushes.stages import qa

CONTRACT = contracts.invocation("vmaf-ffmpeg-quality-metrics")
FPS = 30000 / 1001


def _command(monkeypatch, tmp_path, master, piece_file: str, frames: int = 10, f0: int = 0) -> list:
    """The ffmpeg command `qa.vmaf_scores` builds for one mezzanine piece."""
    seen: list = []
    monkeypatch.setattr(mezzanine, "load_manifest", lambda ctx: {"pieces": {"p": {"file": piece_file}}})
    monkeypatch.setattr(mezzanine, "piece_name", lambda k: "p")
    monkeypatch.setattr(qa, "from_dicts", lambda pieces, fps: [SimpleNamespace(frames=frames, f0=f0)])
    monkeypatch.setattr(qa, "stderr_of", lambda cmd: seen.extend(cmd) or "VMAF score: 99.5")
    run = SimpleNamespace(
        ctx=SimpleNamespace(w=lambda name: tmp_path),
        size=(64, 64),
        fps=FPS,
        master=master,
        master_json={},
        edl={"pieces": []},
    )
    assert qa.vmaf_scores(run) == [99.5]
    return seen


def _graph(cmd: list) -> str:
    return cmd[cmd.index("-filter_complex") + 1]


def _mismatches(graph: str) -> list[str]:
    want = CONTRACT["graph"].format(a=5, b=15, rate=FPS, w=64, h=64)
    return [] if graph == want else [f"graph: {graph} (contract: {want})"]


def test_the_command_honours_the_contract(monkeypatch, tmp_path):
    (tmp_path / "p.mkv").touch()
    cmd = _command(monkeypatch, tmp_path, "master.mp4", "p.mkv", f0=5)
    assert _mismatches(_graph(cmd)) == []
    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == ["master.mp4", tmp_path / "p.mkv"] and CONTRACT["inputs"] == ["master", "mezzanine"]
    assert contracts.argv_mismatches(cmd, CONTRACT["argv"]) == []


@pytest.mark.parametrize(
    ("right", "wrong"),
    [("setpts=N/", "setpts=PTS-STARTPTS+N/"), ("flags=bicubic", "flags=neighbor"), ("[d][r]libvmaf", "[r][d]libvmaf")],
)
def test_a_wrong_option_fails_the_contract(monkeypatch, tmp_path, right, wrong):
    (tmp_path / "p.mkv").touch()
    graph = _graph(_command(monkeypatch, tmp_path, "master.mp4", "p.mkv", f0=5))
    assert _mismatches(graph.replace(right, wrong))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_identical_frames_are_paired(monkeypatch, tmp_path):
    """The real graph, with psnr (the same frame pairing, in every build) in libvmaf's place: the same frames in the
    two containers must compare as identical, which they only do when frame k meets frame k."""
    master, piece = tmp_path / "master.mp4", tmp_path / "p.mkv"
    source = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=30000/1001", "-frames:v", "10"]
    source += ["-pix_fmt", "yuv420p"]
    subprocess.run([*source, "-c:v", "libx264", "-qp", "0", str(master)], check=True)
    subprocess.run([*source, "-c:v", "ffv1", str(piece)], check=True)
    cmd = _command(monkeypatch, tmp_path, master, "p.mkv")
    cmd[cmd.index("-filter_complex") + 1] = _graph(cmd).replace("libvmaf", "psnr")
    done = subprocess.run([str(a) for a in cmd], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    (result,) = [line for line in done.stderr.splitlines() if "PSNR" in line]
    assert "min:inf" in result, result
