"""Layer-1 contract: the ffmpeg detector filters are run as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
import soundfile

from rushes import contracts, media
from rushes.stages import cut, qa

CONTRACT = contracts.invocation("ffmpeg-detectors")


@pytest.fixture
def ran(monkeypatch):
    """Records every ffmpeg command in place of running it."""
    ran: list[list[str]] = []

    def record(cmd):
        ran.append([str(a) for a in cmd])
        return ""

    def capture(cmd, **kwargs):
        record(cmd)
        return SimpleNamespace(stdout=b"", stderr=b"")

    monkeypatch.setattr(qa, "run", capture)
    for module in (media, cut, qa):
        monkeypatch.setattr(module, "stderr_of", record)
    return ran


def _picture(monkeypatch) -> None:
    monkeypatch.setattr(qa, "insert_picture_gates", lambda *a: None)
    monkeypatch.setattr(qa, "probe", lambda path: {"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    run = SimpleNamespace(Q={"max_freeze": 2.0, "max_black": 0.5}, master="m.mp4", duration=10.0, info={}, gates={})
    qa.picture_detector_gates(run)


def _opening(monkeypatch, tmp_path) -> None:
    soundfile.write(tmp_path / "voice.wav", np.zeros(16000, np.float32), 16000)
    monkeypatch.setattr(qa.trimlib, "envelope_file", lambda *a: None)
    monkeypatch.setattr(qa.edgelib, "edges_gate", lambda *a, **kw: (True, {"start": {}}))
    run = SimpleNamespace(
        ctx=SimpleNamespace(w=lambda name: tmp_path / name),
        edl={"edges": {"checked": True}},
        master="m.mp4",
        master_json={},
        duration=10.0,
        fps=30.0,
        speech_words=[],
        Q={},
        info={},
        gates={},
        notices=[],
    )
    qa.edges_gates(run)


RUNS = {
    "picture": ("-filter_complex", lambda mp, tmp: _picture(mp)),
    "opening": ("-vf", _opening),
    "silence": (
        "-af",
        lambda mp, tmp: cut.silence_pieces(tmp / "v.wav", 3.0, {"max_pause": 0.6, "pre_roll": 0.1, "post_roll": 0.1}, -35),
    ),
    "loudness": ("-af", lambda mp, tmp: media.r128("m.wav")),
}


def test_the_stream_check_honours_the_contract(monkeypatch):
    ran: list[list[str]] = []
    monkeypatch.setattr(media, "out", lambda cmd: ran.append([str(a) for a in cmd]) or "{}")
    media.probe("m.mp4")
    assert ran[0][0] == "ffprobe"
    assert contracts.argv_mismatches(ran[0], CONTRACT["probe_argv"]) == []
    for flag in CONTRACT["probe_argv"]:
        i = ran[0].index(flag)
        assert contracts.argv_mismatches(ran[0][:i] + ran[0][i + 1 :], CONTRACT["probe_argv"]), flag


VALUES = {"height": 54, "max_black": 0.5, "shortest": 2.0, "db": -35, "max_pause": 0.6}


def _capture(name: str, ran, monkeypatch, tmp_path) -> list[str]:
    RUNS[name][1](monkeypatch, tmp_path)
    return ran[0]


def _mismatches(argv: list[str], name: str) -> list[str]:
    want = CONTRACT[name]
    if name == "picture":
        first = argv.index("-") + 1
        if argv[first:] != CONTRACT["gray_output"]:
            return ["missing gray output"]
        argv = argv[:first]
    out = contracts.argv_mismatches(argv, CONTRACT["argv"])
    return out + contracts.argv_mismatches(argv, {RUNS[name][0]: want.format(**VALUES), **CONTRACT.get(f"{name}_argv", {})})


@pytest.mark.parametrize("name", sorted(RUNS))
def test_the_command_honours_the_contract(ran, monkeypatch, tmp_path, name):
    assert _mismatches(_capture(name, ran, monkeypatch, tmp_path), name) == []


@pytest.mark.parametrize("name", sorted(RUNS))
def test_a_dropped_or_wrong_filter_option_fails_the_contract(ran, monkeypatch, tmp_path, name):
    argv = _capture(name, ran, monkeypatch, tmp_path)
    i = argv.index(RUNS[name][0]) + 1
    options = argv[i].replace(",", ":").split(":")
    for option in [o for o in options if "=" in o]:
        dropped = argv[i].replace(option, option.split("=")[0])
        assert _mismatches(argv[:i] + [dropped] + argv[i + 1 :], name), option
    assert _mismatches(argv[: i - 1] + argv[i + 1 :], name)
