"""scripts/bench_storyboard.py: the light-read edit compared with the full-read edit."""

import importlib.util
from pathlib import Path

import numpy as np
import soundfile as sf

from rushes.profiles import load

SPEC = importlib.util.spec_from_file_location("bench_storyboard", Path(__file__).parents[1] / "scripts" / "bench_storyboard.py")
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


def _words(lines: list[tuple[float, str]], shift: float = 0.0) -> list[dict]:
    """Hand-made words: each line starts at its time, one word every 0.4 s, 0.3 s long."""
    out = []
    for start, text in lines:
        for k, w in enumerate(text.split()):
            t = start + shift + k * 0.4
            out.append({"w": w, "t0": round(t, 3), "t1": round(t + 0.3, 3)})
    return out


def test_compare_measures_shared_seconds_edges_and_sentences():
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "one"}, {"id": 1, "t0": 6.0, "t1": 8.0, "text": "two"}]
    full = {"pieces": [{"src0": 1.0, "src1": 4.0}, {"src0": 6.0, "src1": 8.0}], "sents": sents, "kept": [0, 1]}
    light = {"pieces": [{"src0": 1.1, "src1": 4.0}], "sents": sents, "kept": [0]}
    r = bench.compare(full, light, 30.0)
    assert r["agree"] == round(2.9 / 5.0, 4)
    assert [s["text"] for s in r["missing"]] == ["two"] and r["extra"] == []
    # two edges are in both (0.1 and 0.0 apart); the lost piece's two edges are in one edit only
    assert (r["edges"], r["edge_max"], r["edges_over"], r["edges_unpaired"]) == (2, 0.1, 0, 2)


def test_compare_of_an_edit_with_itself_is_exact():
    one = {"pieces": [{"src0": 0.5, "src1": 2.0}], "sents": [{"id": 0, "t0": 0.6, "t1": 1.9, "text": "a"}], "kept": [0]}
    r = bench.compare(one, one, 30.0)
    assert (r["agree"], r["edge_p95"], r["missing"], r["extra"]) == (1.0, 0.0, [], [])


def test_two_hand_made_transcripts_go_through_the_repo_retake_and_cut(tmp_path):
    first = (1.0, "the garden grows very well.")
    again = (5.0, "the garden grows very well in spring.")
    last = (10.0, "we water it every single morning.")
    rate = 16000
    voice = np.zeros(int(15 * rate), dtype="float32")
    for w in _words([first, again, last]):
        a, b = int(w["t0"] * rate), int(w["t1"] * rate)
        voice[a:b] = 0.3 * np.sin(2 * np.pi * 180 * np.arange(b - a) / rate)
    sf.write(tmp_path / "voice.wav", voice, rate)
    ing = {
        "main": str(tmp_path / "take.mp4"),
        "duration": 15.0,
        "fps": 30.0,
        "width": 1920,
        "height": 1080,
        "cam": None,
        "audio_file": None,
        "codec": "h264",
        "rotation": 0,
    }
    profile = bench.offline(load("talking-head"))
    full = bench.edit(tmp_path / "full", _words([first, again, last]), profile, ing, tmp_path / "voice.wav")
    # the light read loses the retake: it hears the first take as something else
    heard = [(1.0, "a guarding rose merry bell."), again, last]
    light = bench.edit(tmp_path / "light", _words(heard, shift=0.05), profile, ing, tmp_path / "voice.wav")
    assert len(full["kept"]) == 2 and len(light["kept"]) == 3
    r = bench.compare(full, light, 30.0)
    assert [s["text"] for s in r["extra"]] == ["a guarding rose merry bell."] and r["missing"] == []
    assert 0.5 < r["agree"] < 0.95


def test_beats_break_on_chapters_and_stay_short():
    sents = [{"id": i, "out0": i * 5.0, "out1": i * 5.0 + 4.5, "pause": 0.1} for i in range(5)]
    beats = bench.group_beats(sents, chapter_starts={3}, inserts=[])
    assert [[s["id"] for s in b["sents"]] for b in beats] == [[0, 1], [2], [3, 4]]
    assert beats[2]["why"] == "new chapter"
