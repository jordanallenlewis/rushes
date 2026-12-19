"""cut.selector_target_s: the earned-value selector brings a long talk to about a set length."""

from __future__ import annotations

from rushes.direct.select.signals import TICK_S, sections
from rushes.selector import TARGET_BAND, estimated_runtime, windowed
from rushes.stages import cut as cut_mod

from .test_edges import _cut_ctx


def _sents(n: int, speech: float = 5.0, gap: float = 0.5) -> list[dict]:
    out, t = [], 0.0
    for i in range(n):
        out.append({"id": i, "t0": t, "t1": t + speech, "w0": 4 * i, "w1": 4 * i + 3, "text": f"Sentence number {i} here."})
        t += speech + gap
    return out


def test_the_runtime_estimate_tightens_pauses_like_the_cut():
    sents = _sents(4, 5.0, 3.0)
    speech, runtime = estimated_runtime(sents, {0, 1, 2, 3}, max_pause=0.9)
    assert speech == 20.0 and abs(runtime - (20.0 + 3 * 0.9)) < 1e-9


def test_each_section_gets_its_share_of_the_target():
    sents = _sents(12)
    secs = sections(sents, set(range(12)), salience=[], keep=set(), chapter_starts={6}, density=0.015)
    out = windowed(secs, sents, set(range(12)), target_s=22.0, max_pause=0.9)
    speech, runtime = estimated_runtime(sents, set(range(12)), 0.9)
    want = speech * 22.0 / runtime
    assert [s.max_ticks for s in out] == [round(want / 2 / TICK_S)] * 2
    assert all(s.min_ticks == round(s.max_ticks * TARGET_BAND) for s in out)


def test_an_edit_already_under_the_target_gets_no_window():
    sents = _sents(3)
    secs = sections(sents, {0, 1, 2}, salience=[], keep=set(), chapter_starts=set(), density=0.015)
    assert windowed(secs, sents, {0, 1, 2}, target_s=60.0, max_pause=0.9) == secs


def _take(n: int) -> tuple[list[tuple[str, float, float]], list[tuple[float, float]]]:
    words, voice, t = [], [], 1.0
    for i in range(n):
        start = t
        for k, w in enumerate(["Point", "number", "here", f"really{i}."]):
            words.append((w, t, t + 0.5))
            t += 0.6 if k < 3 else 0.5
        voice.append((start, t))
        t += 1.0
    return words, voice


def test_the_cut_comes_down_to_about_the_target(tmp_path):
    spec, voice = _take(12)  # twelve 2.3 s sentences, about 40 s of edit
    duration = voice[-1][1] + 1.5
    off = _cut_ctx(tmp_path / "a", spec, voice, duration)
    on = _cut_ctx(tmp_path / "b", spec, voice, duration)
    for ctx in (off, on):
        ctx.profile.values.update({"cut.selector": "earned-value", "cut.selector_density": 0.0})
    on.profile.values["cut.selector_target_s"] = 15.0
    base = cut_mod.build_edl(off)
    short = cut_mod.build_edl(on)
    assert base["runtime"] > 30.0 and not short["reject"]
    assert 10.0 <= short["runtime"] <= 19.0  # about the target: whole sentences and the cut's own beats
    assert short["kept_sentences"][0] == 0 and short["kept_sentences"][-1] == 11  # the hook and the ending stay
