"""The bundled sample is the first thing a new user edits: with nothing changed, every final check passes (#1070)."""

import json
import shutil
from pathlib import Path

import pytest

from rushes import edges
from rushes.cli import main
from rushes.profiles import load
from rushes.trims import envelope_file
from rushes.util import run

from .conftest import has_ffmpeg

SAMPLE = Path(__file__).parents[1] / "examples" / "sample-take"
pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def test_the_words_of_the_sample_lie_on_its_sound(tmp_path):
    """Words timed up to 1.7 s early made the last sentence look cut off, so the edit dropped it."""
    words = [dict(w, i=i) for i, w in enumerate(json.loads((SAMPLE / "transcript.json").read_text())["words"])]
    assert all(w["t1"] > w["t0"] for w in words) and all(a["t1"] <= b["t0"] for a, b in zip(words, words[1:]))
    wav = tmp_path / "voice.wav"
    run(["ffmpeg", "-v", "error", "-i", SAMPLE / "take.mp4", "-ac", "1", "-ar", "16000", wav])
    env = envelope_file(wav)
    voiced = env > edges.speech_relative_floor(env) + edges.VOICED_DB
    assert [w["w"] for w in words if not voiced[round(w["t0"] * 100) : round(w["t1"] * 100) + 1].any()] == []
    for style in ("talking-head", "short-vertical"):
        found = edges.unclean_words(words, env, len(env) * edges.HOP, edges.room_of(load(style, hardware="cpu").get), 30.0)
        assert 0 not in found["starts"] and len(words) - 1 not in found["ends"]
        assert next(k for k, w in enumerate(words) if w["w"] == "take.") not in found["ends"]  # 1.64 s of quiet follow


@pytest.mark.e2e
def test_the_sample_passes_every_final_check_with_the_defaults(tmp_path, monkeypatch, capsys):
    """No ``--set``, no profile and no hardware named: warnings count here as well."""
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    take = tmp_path / "take"
    shutil.copytree(SAMPLE, take)
    assert main(["run", str(take), "--to", "qa", "--json"]) == 0, capsys.readouterr().out
    out = take / "_rushes" / "talking-head"
    qa = json.loads((out / "out" / "qa.json").read_text())
    # its last sentence is "Thanks for watching.": the one tip a goodbye gets (docs/reference/editing-rules.md) is right
    assert qa["pass"] and [k for k, ok in qa["gates"].items() if not ok] == ["ends_on_thought"]
    assert qa["info"]["ends_on_thought"]["said"] == "Thanks for watching."
    assert {"frozen_under_speech", "edges_clean"} <= qa["gates"].keys()
    edl = json.loads((out / "work" / "edl.json").read_text())
    assert not edl["edges"].get("override") and edl["cut_sentences"] == [2, 4, 5, 6]  # the last sentence is in it
