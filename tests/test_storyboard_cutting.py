"""An approved storyboard keeps the way its taste cuts: not at all, by silence, or by the words."""

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages.cut import build_edl
from rushes.storyboard import approve, pins

from .test_storyboard_bind import SAID, cut_of, script
from .test_storyboard_board import _laid, spoken

ALL = [{"line": k} for k in range(len(SAID))]
SOME = [{"line": k} for k in (0, 1, 3, 4)]


def spans(edl):
    return [(round(p["src0"], 2), round(p["src1"], 2)) for p in edl["pieces"]]


@pytest.mark.parametrize("engine", ["none", "silence"])
def test_the_video_is_as_long_with_a_storyboard_as_without(tmp_path, engine):
    values = {"cut.engine": engine, "cut.silence_db": -40.0}
    ctx, edl, _ = cut_of(tmp_path, ALL, cutting=engine, **values)
    assert all(not r["why"] for r in read_artifact(ctx.work / "followed" / "cut.json", "followed")["rows"])
    pins.path(ctx.work, "cut").unlink()
    without = build_edl(ctx)
    assert (edl["engine"], spans(edl)) == (engine, spans(without))
    assert (len(edl["pieces"]) > 1) == (engine == "silence")


def test_real_time_keeps_the_pauses_between_neighbours(tmp_path):
    """One line is left out; every pause between two lines that stay next to each other plays whole."""
    _, at = script()
    _, edl, said = cut_of(tmp_path, SOME, cutting="none", **{"cut.engine": "none"})
    assert said == " ".join(SAID[k] for k in (0, 1, 3, 4))
    first, second = edl["pieces"]
    assert first["src0"] < at[0][0] and at[1][1] < first["src1"] < at[2][0]
    assert at[2][1] < second["src0"] < at[3][0] and second["src1"] > at[4][1]


def test_by_silence_only_a_quiet_pause_goes(tmp_path):
    """A sound fills the pause after the first line; the pause after the fourth one is quiet."""
    _, at = script()
    ctx, _, _ = cut_of(tmp_path, SOME, cutting="silence", **{"cut.engine": "silence", "cut.silence_db": -40.0})
    x, rate = sf.read(ctx.w("voice.wav"))
    a, b = (int(t * rate) for t in (at[0][1], at[1][0]))
    x[a:b] += 0.05 * np.sin(np.arange(b - a) * 0.9)
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), rate)
    got = spans(build_edl(ctx))
    plays = lambda t: any(a <= t < b for a, b in got)  # noqa: E731
    middle = lambda k: (at[k][1] + at[k + 1][0]) / 2  # noqa: E731
    assert plays(middle(0)) and not plays(middle(3))


def test_a_storyboard_approved_before_stays_as_it_was(tmp_path):
    _, edl, _ = cut_of(tmp_path, SOME, **{"cut.engine": "none", "cut.max_pause": 0.5})
    assert len(edl["pieces"]) == 4


def test_a_way_of_cutting_that_was_changed_since_counts(tmp_path):
    _, edl, _ = cut_of(tmp_path, SOME, cutting="none", **{"cut.engine": "words", "cut.max_pause": 0.5})
    assert len(edl["pieces"]) == 4


def test_the_storyboard_shows_the_length_of_the_video(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    lines = ["Um, we we measured it.", "Then we waited.", "And it worked."]

    def look():
        got = spoken(lines)
        for k, w in enumerate(rows := got["files"][0]["words"]):  # 2 s more between the sentences
            later = 2.0 * sum(x["w"].endswith(".") for x in rows[:k])
            w["t0"], w["t1"] = w["t0"] + later, w["t1"] + later
        got["files"][0]["duration"] = rows[-1]["t1"] + 0.5
        return got

    words = look()["files"][0]["words"]
    units, doc = _laid(look(), **{"cut.engine": "none"})
    assert [i for u in units for i in u["idx"]] == list(range(len(words))) and not doc["left_out"]
    assert doc["seconds"] == pytest.approx(words[-1]["t1"] - words[0]["t0"], abs=0.1)
    write_artifact(tmp_path / "s.json", "storyboard", doc)
    frozen = approve._frozen((doc, "0" * 16, {}, {}, {}), None, "x", "person")
    assert doc["cutting"] == frozen["cutting"] == "none"

    quiet = look()
    a, b = words[-4]["t1"] + 0.4, words[-3]["t0"] - 0.4  # the last pause; the other one is not quiet
    quiet["files"][0]["quiet"] = [[a, b]]
    shorter = _laid(quiet, **{"cut.engine": "silence"})[1]
    assert shorter["seconds"] == pytest.approx(doc["seconds"] - (b - a), abs=0.1)
    assert "cutting" not in _laid(look())[1]
