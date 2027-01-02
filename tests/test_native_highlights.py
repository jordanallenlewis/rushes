"""Exact choices over small recordings, grids and walls, including ties and missing beats."""

import random
from dataclasses import asdict

import numpy as np
import pytest

from rushes import montage, native, on_beat
from rushes.cache import fingerprint_modules
from rushes.native import highlights as compiled
from rushes.stages import cut
from tests.native_decisions import built, modes, same

RATES = [24.0, 30000 / 1001, 30.0, 24000 / 1001, 60000 / 1001]


def _choice(rng, n, picture=False):
    duration = n / 4
    score = rng.choice([0.0, 0.0, 0.5, 1.0], size=n) if n % 3 else rng.random(n)
    if n % 17 == 0:
        score[:] = 0
    seen = None
    if picture:
        seen = dict(
            view=rng.random((n, 12)), detail=rng.random(n), spoiled=rng.choice([0.0, 0.0, 1.0], size=n), fade=rng.random(n) < 0.05
        )
    a = duration / 2
    sents = (
        [{"id": i, "t0": x, "t1": min(duration, x + 1.7), "text": "आज 日本語"} for i, x in enumerate([a, 0.0, a - 1.0])]
        if n % 3 == 0
        else []
    )
    return cut.HighlightChoice(
        duration,
        float(rng.choice(RATES)),
        {},
        score,
        {},
        seen,
        [a - 0.01, a + 0.005, *rng.uniform(0, duration, n // 15).tolist()],
        [a] if n % 2 else [],
        sents,
        [[a - 0.25, a + 1.25]] if n % 4 == 0 else [],
        [(1.0, 1.75)] if n % 7 == 0 else [],
        float(rng.choice([2.0, 6.0, 7.5, 12.0])),
        (float(rng.choice([0.5, 1.0, 1.5])), float(rng.choice([2.0, 3.5, 4.0]))),
    )


def _grid(times, period=0.5):
    return cut.BeatGrid({}, times, np.arange(len(times)) % 4 == 0, period, "track", ("a", "b"))


@built
def test_highlight_shots_and_every_fit_in_one_call(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2106)
    for i in range(300):
        choice = _choice(rng, int(rng.integers(12, 160)), i % 15 == 0)
        same(compiled.shots(choice), choice._shots_python())
        fps = float(rng.choice(RATES))
        times = np.arange(0.0, 17.0, 0.5)
        if i % 4 == 0:
            times[1:] += rng.uniform(-0.02, 0.02, len(times) - 1)
        grid = _grid(times)
        args = (choice, grid, [], [], fps)
        same(compiled.attempts(*args, cut.MAX_BEAT_TRIES), cut._beat_attempts_python(*args))


@built
def test_highlight_retries_once_for_the_entire_grid(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    choice = _choice(np.random.default_rng(2110), 128)
    choice.include = []
    choice.target_s = 8.0
    calls = []

    def spy(name, data, *, samples):
        calls.append(name)
        return native.text(name, data, room=1, samples=samples)

    monkeypatch.setattr(compiled, "text", spy)
    for times in (np.array([]), np.array([0.0]), np.arange(0.0, 20.0, 0.5)):
        args = choice, _grid(times), [], [(0.0, 32.0)], choice.fps
        same(compiled.attempts(*args, 6), (None, 6))
        same(cut._beat_attempts_python(*args), (None, 6))
    assert calls == ["beat_edits"] * 3
    same(compiled.shots(choice), choice._shots_python())


@built
def test_storyboard_frame_ties_and_room(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2107)
    for _ in range(300):
        spans = [(j * 4.0, j * 4.0 + rng.uniform(0.1, 3.9)) for j in range(rng.randrange(1, 15))]
        part = rng.choices([None, 1, 2, 3, 4], k=len(spans))
        times = np.arange(0.0, 32.0, rng.choice([0.25, 0.5, 0.75]))
        args = spans, part, times, np.arange(len(times)) % 4 == 0
        opts = dict(fps=rng.choice(RATES), reach_s=0.25, blocked=[(3.9, 4.0)], ends=[0.0, 12.0, 60.0])
        got = compiled.nudge(*args, **opts)
        assert got is not None
        same(asdict(got), asdict(on_beat.nudge(*args, **opts)))


@built
def test_wall_protection_deals_and_mask_ties(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2108)
    for i in range(200):
        pool = [(str(rng.randrange(4)), float(rng.randrange(3))) for _ in range(rng.randrange(1, 21))]
        protect = [(0.0, 0.0, 1.0, 0.125), (rng.random(), 0.375, 0.25, 0.2)] if i % 3 else []
        mask = np.eye(10, dtype=np.float32) if i % 10 == 0 else None
        args = (
            pool,
            random.Random(i),
            rng.choice([1, 8, 16, 64, 256]),
            rng.choice(RATES),
            rng.choice([None, 120.0, 171.0]),
            -0.1,
            protect,
            12 if i % 2 else 0,
            mask,
            16 / 9,
        )
        got = compiled.layout(*args)
        assert got is not None

        def unpack(a):
            steps, mark, coverage = a
            return [asdict(step) for step in steps], mark, coverage

        same(unpack(got), unpack(montage._layout_python(*args)))


@built
def test_finished_shot_reason_ranks(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2111)
    for i in range(200):
        n = int(rng.integers(80, 256))
        choice = _choice(rng, n)
        choice.signals = (
            {
                "loudness": rng.random(n),
                "speech": rng.choice([0.0, 1.0], size=n),
                "onsets": np.zeros(n),
                "picture": rng.choice([0.0, 0.25, 0.75], size=n),
            }
            if i % 10
            else {}
        )
        pieces = choice._shots_python()
        same(compiled.reasons(choice, pieces), choice._reasons_python(pieces))


@built
def test_whole_highlight_stage_and_grid(tmp_path, monkeypatch):
    from tests.test_highlights import _ride_ctx
    from tests.test_on_beat import _library, clicks, steady

    monkeypatch.setattr(cut, "highlight_look", lambda *_: None)
    options = _library(tmp_path, clicks(steady(120, 70), 70), bpm=120)
    ctx = _ride_ctx(tmp_path, **options)
    native.differences.clear()
    for mode in ("off", "shadow", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        edl = cut.build_edl(ctx)
        data = [ctx.w(name + ".json").read_bytes() for name in ("highlights", "music")]
        if mode == "off":
            original = edl, data
        else:
            same((edl, data), original)
    assert native.differences.items() >= dict.fromkeys(("highlight_shots", "highlight_reasons", "beat_edits"), 0.0).items()


@built
def test_highlight_bounds_and_set_resize(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for name in ("highlight_shots", "beat_edits", "highlight_reasons", "montage_plan"):
        assert native.text(name, b"[", samples=np.zeros(1)) is None
    assert native.text("board_beats", b"[]") is None
    choice = _choice(np.random.default_rng(2113), 100)
    choice.score[4] = np.inf
    assert compiled.shots(choice) is None
    times = np.arange(0.0, 4.0, 0.05)
    assert compiled.nudge([(0.0, 2.0)], [1], times, times == 0, fps=30.0, reach_s=0.25, ends=[0.0, 4.0]) is None


def test_highlight_oracles_keep_python(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from rushes.stages import qa

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("loaded by a checker"))
    choice = _choice(np.random.default_rng(2114), 128)
    assert choice._shots_python()
    assert cut._beat_attempts_python(choice, _grid(np.arange(0.0, 12.0, 0.5)), [], [], 30.0)
    assert on_beat.nudge([(0.0, 2.0)], [1], [0.0, 2.0], [True, True], fps=30.0, reach_s=0.25).at == [0, 1]
    monkeypatch.setattr(qa.soundrun, "planned_track", lambda *_: None)
    run = SimpleNamespace(art=lambda *_: {"on_beat": True}, ctx=None, fps=30.0, info={}, gates={})
    qa.cuts_on_beat_gate(run, tmp_path / "unused.wav")
    assert run.gates == {"cuts_on_beat": False}
    for name in ("rushes.stages.cut", "rushes.montage"):
        assert "rushes.native.highlights" not in fingerprint_modules(name)


def test_highlight_library_modes(monkeypatch):
    choice = _choice(np.random.default_rng(2115), 128)
    modes(monkeypatch, "highlight_shots", lambda: compiled.shots(choice))
    modes(monkeypatch, "beat_edits", lambda: compiled.attempts(choice, _grid(np.arange(0.0, 12.0, 0.5)), [], [], 30.0, 6))
    modes(monkeypatch, "highlight_reasons", lambda: compiled.reasons(choice, []))
    modes(monkeypatch, "board_beats", lambda: compiled.nudge([], [], [0.0], [True], fps=30.0, reach_s=0.25))
    modes(
        monkeypatch, "montage_plan", lambda: compiled.layout([("a", 0.0)], random.Random(0), 4, 30.0, None, 0.0, [], 0, None, 1.0)
    )


@built
def test_shot_bounded_by_a_numpy_step_preserves_scalar_rounding(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    score = np.zeros(40)
    score[2:4] = 1.0
    choice = cut.HighlightChoice(10.0, 30.0, {}, score, {}, None, [], [], [], [], [(1.0, 1.5)], 0.59, (0.59845, 0.59845))
    want = choice._shots_python()
    assert type(want[0]["src1"]) is np.float64
    same(compiled.shots(choice), want)


@built
def test_uneven_shots_and_off_grid_joins(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2122)
    for _ in range(150):
        n = int(rng.integers(16, 256))
        choice = _choice(rng, n)
        choice.duration -= rng.random() * 0.18
        choice.shot_s = (float(rng.uniform(0.25, 1.78)), float(rng.uniform(2.0, 5.0)))
        choice.target_s = float(rng.uniform(2, 19))
        choice.blocked = [(v, v + rng.random() * 0.9) for v in rng.uniform(0, choice.duration - 1, 3).tolist()]
        choice.joins = sorted(rng.uniform(1, choice.duration - 1, int(rng.integers(0, 4))).tolist())
        if n % 9 == 0:
            choice.shot_s = (1.5, 0.75)
        period = float(rng.uniform(0.29, 0.82))
        same(compiled.shots(choice), choice._shots_python())
        if on_beat.whole_beats(period, *choice.shot_s, choice.fps):
            grid = _grid(np.arange(0.0, min(choice.target_s + 8, 28.0), period), period)
            args = choice, grid, [], [], choice.fps
            same(compiled.attempts(*args, 6), cut._beat_attempts_python(*args))
