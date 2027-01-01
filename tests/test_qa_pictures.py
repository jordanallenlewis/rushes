"""QA's master scan must match both of the former reads."""

import re
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import media
from rushes.stages import qa


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("freeze", [False, True])
def test_split_matches_both_reads(tmp_path, monkeypatch, freeze):
    # A moving picture, a frozen black interval, then movement. A second scale changes the small pictures.
    path = tmp_path / "control.mkv"
    source = "testsrc2=size=640x480:rate=30:duration=2,drawbox=color=black:t=fill:enable='between(n,12,38)'"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "ffv1", path], check=True)
    vf = "scale=320:-2,blackdetect=d=0.10:pix_th=0.06"
    if freeze:
        vf += ",freezedetect=n=0.002:d=0.50"
    expected = media.detect_runs(path, vf)
    gray = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            "scale=96:72:flags=area,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    calls = []
    original = qa.run

    def record(cmd, **kwargs):
        calls.append(cmd)
        return original(cmd, **kwargs)

    monkeypatch.setattr(qa, "run", record)
    messages, frames = qa._read_pictures(path, vf)
    assert len(calls) == 1 and calls[0].count("-i") == 1
    assert frames.shape == (60, 72, 96) and frames.tobytes() == gray
    events = r"(?:black_start|black_end|freeze_start|freeze_end): *[\d.]+"
    assert re.findall(events, messages) == re.findall(events, expected)
    assert "black_start" in messages
    assert ("freeze_start" in messages) == freeze


def test_failed_master_scan_does_not_accept_partial_pictures(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "probe", lambda path: {"streams": [{"codec_type": "video", "width": 640, "height": 360}]})

    def failed(cmd, check, **kwargs):
        result = subprocess.CompletedProcess(cmd, 1, stdout=bytes(96 * 54), stderr=b"decode failed")
        if check:
            result.check_returncode()
        return result

    monkeypatch.setattr(subprocess, "run", failed)
    with pytest.raises(subprocess.CalledProcessError) as error:
        qa._read_pictures(tmp_path / "bad.mp4", "scale=320:-2,blackdetect")
    assert error.value.stderr == b"decode failed"


def test_beat_scan_also_supplies_the_detector_gates(monkeypatch):
    monkeypatch.setattr(qa, "_master_scan", lambda r: pytest.fail("reread the master"))
    scan = ("black_start:0 black_end:1", np.zeros((1, 54, 96), np.uint8))
    r = SimpleNamespace(Q={"max_freeze": 0}, picture_scan=scan, duration=5, info={}, gates={}, fps=30, master_json={}, edl={})
    qa.picture_detector_gates(r)
    assert not r.gates["no_black"] and not r.gates["no_blank_frames"]
    assert r.picture_scan is None
