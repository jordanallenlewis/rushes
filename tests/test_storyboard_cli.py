"""``rushes storyboard make`` and ``show`` on the sample take, without a model."""

import json
import shutil
from pathlib import Path

import pytest

from rushes.cli import main
from rushes.storyboard import board

SAMPLE = Path(__file__).parents[1] / "examples" / "sample-take"


@pytest.fixture
def take(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    folder = tmp_path / "take"
    folder.mkdir()
    for name in ("take.mp4", "transcript.json"):
        shutil.copy(SAMPLE / name, folder / name)
    return folder


def test_make_then_show(take, tmp_path, capsys):
    events = tmp_path / "events.jsonl"
    assert main(["storyboard", "make", str(take), "--sketch", "--json", "--events", str(events)]) == 0
    doc = json.loads(capsys.readouterr().out)["data"]
    assert doc["beats"] and all(b["heard"]["text"] for b in doc["beats"]) and doc["made"]["by"] == "rules"
    steps = [json.loads(x) for x in events.read_text().splitlines()]
    assert steps[-1]["step"] == "done" and any(s["step"] == "sketch" and s["board"]["beats"] for s in steps)
    assert main(["storyboard", "show", str(take)]) == 0
    text = capsys.readouterr().out
    assert board.show(doc).strip() == text.strip() and "Heard" in text
    assert not (take / "_rushes" / "talking-head" / "work" / "sentences.json").exists()


def test_show_before_make_names_the_next_step(take, capsys):
    assert main(["storyboard", "show", str(take), "--json"]) != 0
    assert "rushes storyboard make" in json.loads(capsys.readouterr().out)["error"]["fix"]
