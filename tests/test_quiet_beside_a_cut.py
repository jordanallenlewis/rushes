"""A sentence taken out by hand of an edit that does not go by words takes its quiet along (#953): the pause left there is
as long as at every other cut of that engine. Made-up sound and words only."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from rushes.cut_spans import with_quiet
from rushes.stages.cut import build_edl

from .test_edges import _cut_ctx

RATE = 16000
PRE, POST = 0.2, 0.3
SAID = [(3.0, 5.0), (7.0, 9.0), (11.5, 14.0), (17.0, 19.0), (22.0, 24.0)]
SPEC = [(w, a + k * (b - a) / 3, a + (k + 1) * (b - a) / 3 - 0.02) for a, b in SAID for k, w in enumerate(["We", "went", "on."])]


def _edl(tmp_path, monkeypatch, engine, cut=(), more=(), keep=(), **settings):
    """An edit of five sentences, each heard from 0.05 s before its written start to 0.1 s after its written end."""
    ctx = _cut_ctx(tmp_path, SPEC, [], 27.0, edits={"cut": list(cut), "keep": list(keep)})
    ctx.profile.values.update({"cut.engine": engine, "cut.pre_roll": PRE, "cut.post_roll": POST, "cut.max_pause": 0.6,
                               "cut.min_piece": 0.1, "cut.target_s": 60.0} | settings)  # fmt: skip
    t = np.arange(27 * RATE) / RATE
    x = 0.0005 * np.random.default_rng(0).standard_normal(len(t))
    for a, b in [*((a - 0.05, b + 0.1) for a, b in SAID), *more]:
        at = (t >= a) & (t < b)
        x[at] += 0.3 * np.sin(2 * np.pi * 150 * t[at])
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), RATE)

    def program(cmd, **kw):
        """auto-editor: what is loud, with its margin."""
        spans = [(a - 0.05 - PRE, b + 0.1 + POST) for a, b in SAID]
        clips = [{"offset": round(a * 1000), "dur": round((b - a) * 1000)} for a, b in spans]
        ctx.w("auto-editor.v3").write_text(json.dumps({"timebase": "1000/1", "a": [clips]}))

    if engine == "auto-editor":
        monkeypatch.setattr("rushes.stages.cut.run", program)
        monkeypatch.setattr("rushes.stages.cut.which", lambda name: name)
    return build_edl(ctx), x


def _quiets(edl, x):
    """The seconds of quiet between the sounds of the edit, over every join."""
    parts = [np.abs(x[round(p["src0"] * RATE) : round(p["src1"] * RATE)]) > 0.02 for p in edl["pieces"]]
    loud = np.flatnonzero(np.concatenate(parts))
    gaps = np.diff(loud) / RATE
    return [round(float(g), 2) for g in gaps[gaps > 0.1]]


@pytest.mark.parametrize("engine", ["silence", "auto-editor", "highlights", "none"])
def test_the_quiet_at_a_sentence_taken_out_is_that_of_every_other_cut(tmp_path, monkeypatch, engine):
    for n, cut in enumerate([(1,), (3,), (1, 3), (2, 3)]):
        (tmp_path / str(n)).mkdir()
        edl, x = _edl(tmp_path / str(n), monkeypatch, engine, cut)
        assert edl["cut_sentences"] == sorted(cut)
        whole = [round(b0 - 0.05 - a1 - 0.1, 2) for (_, a1), (b0, _) in zip(SAID, SAID[1:])]  # the waits as recorded
        gone = [k for k in range(4) if k in cut or k + 1 in cut]
        quiets = _quiets(edl, x)
        usual = [PRE + POST] * (4 - len(cut)) if engine in ("silence", "auto-editor") else None
        if usual is None:  # these two close no wait: only the ones at the sentence that went are cuts
            assert len(quiets) == 4 - len(cut)
            quiets = [q for q in quiets if q not in [w for k, w in enumerate(whole) if k not in gone]]
            usual = [PRE + POST] * (1 if cut != (1, 3) else 2)
        assert quiets == pytest.approx(usual, abs=0.07), cut  # a frame on each side


@pytest.mark.parametrize("engine", ["silence", "auto-editor", "highlights", "none"])
def test_the_first_and_the_last_sentence_leave_no_wait_behind(tmp_path, monkeypatch, engine):
    edl, _ = _edl(tmp_path, monkeypatch, engine, (0, 4))
    first, last = edl["pieces"][0], edl["pieces"][-1]
    if engine in ("highlights", "none"):  # what is seen before the first and after the last sound is no wait
        assert (first["src0"], first["src1"]) == pytest.approx((0.0, 2.85), abs=0.04)
        assert (last["src0"], last["src1"]) == pytest.approx((24.2, 27.0), abs=0.04)
        first, last = edl["pieces"][1], edl["pieces"][-2]
    assert first["src0"] == pytest.approx(7.0 - 0.05 - PRE, abs=0.04)
    assert last["src1"] == pytest.approx(19.0 + 0.1 + POST, abs=0.04)


@pytest.mark.parametrize("engine", ["silence", "none"])
def test_a_sound_beside_it_stays_with_its_room(tmp_path, monkeypatch, engine):
    edl, _ = _edl(tmp_path, monkeypatch, engine, (2,), more=[(15.4, 15.8)])  # a knock after the sentence
    (p,) = [p for p in edl["pieces"] if p["src0"] <= 15.4 and p["src1"] >= 15.8]
    assert p["src0"] == pytest.approx(15.4 - PRE, abs=0.04)


def test_without_a_sentence_taken_out_nothing_changes(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr("rushes.stages.cut.sound_spans", lambda *a: called.append(a) or [])
    edl, _ = _edl(tmp_path, monkeypatch, "none")
    assert not called and [(p["src0"], p["src1"]) for p in edl["pieces"]] == [(0.0, 27.0)]


def test_a_sentence_put_back_beats_the_one_taken_out(tmp_path, monkeypatch):
    edl, _ = _edl(tmp_path, monkeypatch, "none", (1,), keep=(1,))
    assert edl["cut_sentences"] == [] and len(edl["pieces"]) == 1


def test_the_stretch_never_reaches_into_what_stays():
    gone = lambda *a, **k: [(round(x, 3), round(y, 3)) for x, y in with_quiet(*a, 0.2, 0.3, 30.0, **k)]  # noqa: E731
    assert gone([(5, 7)], [(2, 4), (9, 10)], [(2, 4), (5, 7), (9, 10)]) == [(4.3, 8.8)]
    assert gone([(5, 7)], [(2, 4.9), (7.1, 10)], [(2, 10)]) == [(5, 7)]  # no quiet at all: the sentence alone
    assert gone([(5, 7)], [(2, 4), (9, 10)], []) == [(4.3, 8.8)]  # a recording too quiet to hear: by the sentences
    assert gone([(5, 7)], [], [(0, 30)]) == [(5, 7)]  # a machine that runs throughout
    assert gone([(5, 7)], [(2, 4), (9, 10)], [(4.8, 7.2)]) == [(4.3, 8.8)]  # its own first and last sound go with it
    assert gone([(5, 7), (7.5, 8)], [(2, 4), (9, 10)], [(5, 7), (7.5, 8)]) == [(4.3, 8.8)] * 2  # two in a row leave one pause
    assert gone([(5, 7)], [], []) == [(0.0, 30.0)]
    # the written end of the sentence before lies a little inside the one that goes: it still stays
    assert gone([(5, 7)], [(2, 5.05), (9, 11)], []) == [(5, 8.8)]


def test_quiet_footage_is_no_pause():
    """An edit by picture, or without cuts, shows what is quiet: a demo without a word stays when a line beside it goes."""

    def gone(drops, stays, joins=()):
        return [(round(x, 2), round(y, 2)) for x, y in with_quiet(drops, stays, [], 0.2, 0.3, 60.0, joins)]

    assert gone([(10, 12)], []) == [(9.9, 12.1)]  # the only sentence of the take
    assert gone([(4, 6)], [(10, 12)]) == [(3.9, 9.8)]  # what is seen before the first sound stays, the wait goes
    assert gone([(10, 12)], [(7, 9), (50, 52)]) == [(9.3, 12.1)]  # a wait before it, a demo after it
    assert gone([(10, 12), (13, 14)], [(7, 9), (17, 19)]) == [(9.3, 13), (12, 16.8)]  # two in a row take their wait along
    assert gone([(10, 12)], [(7, 9), (15, 17)], [9.5, 14.0]) == [(9.9, 12.1)]  # the quiet of three recordings


@pytest.mark.parametrize("engine", ["highlights", "none"])
def test_a_long_quiet_stretch_beside_the_sentence_stays(tmp_path, monkeypatch, engine):
    """The take's only two sentences go; what was filmed without a word before, between and after them is the edit."""
    monkeypatch.setitem(globals(), "SAID", [(9.0, 10.0), (19.0, 20.0)])
    monkeypatch.setattr("rushes.cut_spans.FOOTAGE_S", 5.0)
    monkeypatch.setitem(globals(), "SPEC", [("One.", 9.0, 10.0), ("Two.", 19.0, 20.0)])
    edl, _ = _edl(tmp_path, monkeypatch, engine, (0, 1))
    want = [(0.0, 8.85), (10.2, 18.85), (20.2, 27.0)]
    assert [(p["src0"], p["src1"]) for p in edl["pieces"]] == [pytest.approx(w, abs=0.04) for w in want]


@pytest.mark.parametrize("engine", ["silence", "auto-editor", "highlights", "none"])
@pytest.mark.parametrize("wait", [2.0, 5.0, 7.5])
def test_two_long_waits_do_not_meet_either(tmp_path, monkeypatch, engine, wait):
    said = [(1.0, 3.0), (3.0 + wait, 5.0 + wait), (5.0 + 2 * wait, 6.0 + 2 * wait)]
    monkeypatch.setitem(globals(), "SAID", said)
    monkeypatch.setitem(globals(), "SPEC", [(w, a, b) for w, (a, b) in zip(["One.", "Two.", "Three."], said)])
    edl, x = _edl(tmp_path, monkeypatch, engine, (1,))
    assert _quiets(edl, x) == [pytest.approx(PRE + POST, abs=0.07)]


def test_a_kept_sentence_that_is_too_quiet_to_hear_stays(tmp_path, monkeypatch):
    edl, _ = _edl(tmp_path, monkeypatch, "none", (1,), **{"cut.silence_db": -5.0})
    assert 0 in edl["kept_sentences"] and edl["pieces"][0]["src1"] == pytest.approx(5.0 + POST, abs=0.04)


@pytest.mark.parametrize("engine", ["silence", "auto-editor", "highlights", "none"])
def test_closing_waits_keeps_every_answer_and_requested_stretch(tmp_path, monkeypatch, engine):
    rng = np.random.default_rng(953)
    for n in range(20):
        said = [(a, a + round(rng.uniform(0.15, 0.8), 2)) for a in (1, 3, 5, 7, 9)]
        monkeypatch.setitem(globals(), "SAID", said)
        monkeypatch.setitem(globals(), "SPEC", [(w, *s) for w, s in zip(["Did you?", "Wait.", "No.", "Sorry.", "Never."], said)])
        cut = [1, 3] if not n else sorted(rng.choice(5, size=2, replace=False).tolist())
        starts = rng.choice([2.1, 4.1, 6.1, 8.1, 10.1], size=2, replace=False).tolist()
        include = [[a, a + round(rng.uniform(0.04, 0.7), 2)] for a in starts]
        folder = tmp_path / str(n)
        folder.mkdir()
        edl, _ = _edl(folder, monkeypatch, engine, cut, **{"cut.include": include})
        assert edl["cut_sentences"] == cut
        for a, b in [*(s for i, s in enumerate(said) if i not in cut), *include]:
            assert any(p["src0"] <= a and p["src1"] >= b for p in edl["pieces"]), (n, a, b)


def test_highlights_keeps_the_requested_wait(tmp_path, monkeypatch):
    edl, _ = _edl(tmp_path, monkeypatch, "highlights", (2,), **{"cut.include": [[9.6, 11.1]]})
    assert any(p["src0"] <= 9.6 and p["src1"] >= 11.1 for p in edl["pieces"])


def test_highlights_keeps_a_short_answer_between_two_cuts(tmp_path):
    said = [("Did you sign?", 1, 2), ("Uh, wait.", 3, 3.8), ("No.", 5, 5.3), ("Sorry again.", 7, 8), ("I refused.", 9, 10)]
    ctx = _cut_ctx(tmp_path, said, [(a, b) for _, a, b in said], 12, edits={"cut": [1, 3]})
    ctx.profile.values.update({"cut.engine": "highlights", "cut.pre_roll": PRE, "cut.post_roll": POST})
    assert build_edl(ctx)["cut_sentences"] == [1, 3]
