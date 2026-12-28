"""Layer-1 contract of the ingest family (DESIGN 8.3): the ffprobe and ffmpeg command lines that read the take's files
and place each extra one on the voice's clock are the ones components/registry.yaml states."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from rushes import contracts, media
from rushes.stages import ingest

CONTRACT = contracts.invocation("ffprobe-start-time-offsets-ffmpeg-axcorr")


@pytest.fixture
def calls(ctx_factory, monkeypatch):
    """Runs the ingest stage on a main and a camera file with recorders in place of ffprobe and ffmpeg; returns the
    command lines and the ingest record."""
    values = {"ingest.cam": "cam*", "ingest.sync": "xcorr", "broll.enabled": False}
    values |= {"rushes.main.video_delay_ms": 0, "rushes.cam.video_delay_ms": 0}
    ctx = ctx_factory(**values)
    ctx.work.mkdir(parents=True, exist_ok=True)
    (ctx.take / "main.mp4").write_bytes(b"main" * 10)
    (ctx.take / "cam.mp4").write_bytes(b"cam")
    seen: dict[str, list[list[str]]] = {"probe": [], "tail": [], "ffmpeg": []}
    video = {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "30/1"}
    video |= {"start_time": "1.500000", "duration": "8.0"}
    answer = {"streams": [video, {"codec_type": "audio"}], "format": {"duration": "10.0", "start_time": "1.000000"}}

    def fake_out(cmd, **kw):
        if "packet=pts_time" in cmd:  # the last picture of a file (media.last_picture): 1/30 s before its stream ends
            seen["tail"].append([str(c) for c in cmd])
            return "9.433333\n9.466667\n"
        if "packet=pts" in cmd:  # whether there is more than one picture (media.one_picture): only the first two are asked
            assert "%+#2" in cmd
            return "0\n512\n"
        seen["probe"].append([str(c) for c in cmd])
        return json.dumps(answer)

    sound = np.random.default_rng(1).standard_normal(16000).astype(np.float32) * 0.1  # 2 s at 8 kHz

    def fake_run(cmd, **kw):
        argv = [str(c) for c in cmd]
        seen["ffmpeg"].append(argv)
        rate = int(argv[argv.index("-ar") + 1])
        # the camera heard the same sound 0.25 s later
        x = np.repeat(sound, 6) if rate == 48000 else np.concatenate([np.zeros(2000, np.float32), sound])
        sf.write(argv[-1], x, rate, subtype="FLOAT")

    monkeypatch.setattr(media, "out", fake_out)
    monkeypatch.setattr(media, "_last_packet", lambda *args: (11.0, False))
    monkeypatch.setattr(ingest, "run", fake_run)
    monkeypatch.setattr(ingest, "detect_vfr", lambda *a, **kw: (False, {}))
    ingest.ingest(ctx)
    return ctx, seen, json.loads(ctx.w("ingest.json").read_text())


def test_the_probe_honours_the_contract(calls):
    _ctx, seen, record = calls
    for argv in seen["probe"]:
        assert argv[0] == "ffprobe" and contracts.argv_mismatches(argv, CONTRACT["probe"]) == []
    # both start times come back from that probe: the picture ends 8 s after its stream's 0.5 s lead over the container
    assert media.picture_end(media.probe("main.mp4")) == 8.5
    assert record["duration"] == 10.0
    assert record["picture_end"] == {"main": 8.5, "cam": 8.5}  # the last picture agrees with what the container says
    assert [argv[0] for argv in seen["tail"]] == ["ffprobe", "ffprobe"]


@pytest.mark.parametrize(("key", "source", "target"), [("voice", "main.mp4", "voice.wav"), ("sync", "cam.mp4", "cam_audio.wav")])
def test_the_extracts_honour_the_contract(calls, key, source, target):
    ctx, seen, _record = calls
    (argv,) = [a for a in seen["ffmpeg"] if a[-1] == str(ctx.w(target))]
    assert argv[argv.index("-i") + 1] == str(ctx.take / source)
    assert contracts.argv_mismatches(argv, contracts.filled(CONTRACT[key], track=0)) == []


@pytest.mark.parametrize("key", ["probe", "voice", "sync"])
def test_a_mutated_flag_fails_the_contract(calls, key):
    ctx, seen, _record = calls
    if key == "probe":
        argv = seen["probe"][0]
    else:
        (argv,) = [a for a in seen["ffmpeg"] if a[-1] == str(ctx.w("voice.wav" if key == "voice" else "cam_audio.wav"))]
    want = contracts.filled(CONTRACT[key], track=0)
    for flag, v in want.items():
        i = argv.index(flag)
        assert contracts.argv_mismatches(argv[:i] + argv[i + (1 if v is True else 2) :], want), f"dropping {flag} passed"
        if v is not True:
            assert contracts.argv_mismatches([*argv[: i + 1], "zz", *argv[i + 2 :]], want), f"changing {flag} passed"


def test_the_offset_comes_from_those_extracts(calls):
    _ctx, _seen, record = calls
    assert record["offsets"]["cam"] == 0.25  # file time = voice time + offset
