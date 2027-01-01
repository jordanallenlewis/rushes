"""The stage can use Blood. The reference picker, judge, scorer and renderer stay independently callable."""

from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest

from rushes import native
from rushes.cache import fingerprint_modules
from rushes.native import thumbnails as kernels
from rushes.thumbs import assemble, compositor, decontam, judge, pick, score
from tests.native_decisions import built, modes, same
from tests.test_thumbs_assemble import _creative, _synthetic_inputs
from tests.test_thumbs_compositor import _brief, _synthetic_assets


def pixels(got, want):
    assert got is not None and got.shape == want.shape and got.dtype == want.dtype
    assert got.tobytes() == want.tobytes()


@built
def test_thumbnail_pool_time_slices_groups_and_complete_order(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(611420)
    for case in range(800):
        n = int(rng.integers(1, 200))
        fps = (30000 / 1001, 24000 / 1001, 60, 25)[case % 4]
        times = (np.cumsum(rng.choice([1, 2, 3, 18, 59, 60, 180, 360], n)) / fps).tolist()
        metrics = rng.random((n, 4)) * [255, 1, 100, 600]
        if case % 3 == 0:
            metrics[::2] = [120, 0, 2, 40]
        if case % 7 == 0:
            metrics[:, 3] = 0
        if case % 5 == 0:
            metrics[:, 0] = rng.choice([0, 8, 120, 247, 255], n)
        shots = times[:: int(rng.integers(2, 15))] if case % 4 else []
        sentences = times[1::6] if case % 5 else None
        paused = set(times[::3]).__contains__
        cap = int(rng.choice([1, 3, 8, 24, 48, 120, 240]))
        args = (times, metrics, shots, sentences, list(range(n)), paused, cap)
        got = kernels.pool(*args)
        same(got, pick._pool_python(*args))
        assert sorted(got[0] + got[1]) == list(range(n))


@built
def test_thumbnail_previews_match_all_reductions_and_clip_edges(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(9512)
    for i in range(210):
        h, w = ((180, 320), (320, 180), (3, 3), (91, 211), (9, 9), (8, 16), (131, 67))[i % 7]
        grey = rng.random((4, h, w), dtype=np.float32) * 255
        grey[1] = grey[0]
        grey[2, ::2] = 8
        grey[2, 1::2] = 247
        grey[3] = 0 if i % 3 else 255
        if h * w > np.getbufsize() and not kernels._flat_sum(np.getbufsize()):
            # NumPy builds with chunked reductions need the reference for large frames.
            assert kernels.measure(grey) is None
            grey = grey[:, :32, :32]
        pixels(kernels.measure(grey), pick._measure_python(list(grey)))


def test_thumbnail_pause_and_nearest_indices_hold_the_original_boundaries():
    rng = np.random.default_rng(202601)
    for _ in range(110):
        times = (rng.integers(0, 90, size=12) / 4).tolist()
        faces = [{"t": t} for t in times]
        words = [
            dict(
                t0=t,
                t1=t + float(rng.choice([0, 0.1, 0.6, 1.0])),
                w=str(rng.choice(["leap", "café! ", "語。", "אל?", "هل", "leak."])),
            )
            for t in sorted(times)
        ]
        nearest = pick._nearest_face(faces)
        paused = pick._pause_test(words)
        for t in [*times, *(word["t1"] for word in words), *(t + 0.125 for t in times), -1.0, 30.0]:
            assert nearest(t) == min(range(len(faces)), key=lambda i: abs(times[i] - t))
            assert paused(t) is pick.pause_at(t, words)


@built
def test_thumbnail_picker_whole_pass_ties_refinement_and_missing_frames(monkeypatch):
    rng = np.random.default_rng(52)
    frames = rng.integers(0, 256, (12, 54, 96, 3), np.uint8)
    frames[1:4] = frames[0]
    faces = [dict(t=i * 1001 / 30000, yaw=0.0, pitch=0.0, box=[0.31, 0.27, 0.25, 0.29]) for i in range(0, 3600, 30)]
    words = [dict(t0=i + 0.2, t1=i + 0.76, w="早安!" if i % 3 else "año") for i in range(120)]
    rush = Path("take.mov")
    analysis = {"rushes": {"main": {"rush": rush.name, "faces": faces, "offset": 0.125, "scenes": [{"t": 40.0}, {"t": 60.0}]}}}

    def measure(t, rgb):
        if int(t) % 11 == 0:
            return None
        return dict(
            box=[20, 8, 60, 43], ear=0.28, mar=0.03, gaze=0.1, smile=0.64, blink=0.01, embedding=[0.6, 0.5, int(t) % 3 * 0.2]
        )

    monkeypatch.setattr(pick, "_src_fps", lambda _: 30000 / 1001)
    for missing in (False, True):

        def grab(_source, times, *args, holes=missing, **kwargs):
            for i, t in enumerate(times):
                frame = frames[int(t * 5) % len(frames)]
                yield [t], None if holes and i % 21 == 1 else (frame[:40] if holes and i % 12 == 5 else frame)

        monkeypatch.setattr(pick, "grab_many", grab)

        def run(compiled):
            return pick.pick_frame_scores(analysis, rush, 6, words=words, measure=measure, max_candidates=48, compiled=compiled)

        monkeypatch.setenv("RUSHES_NATIVE", "only")
        want = run(False)
        assert want
        same(run(True), want)
        monkeypatch.setenv("RUSHES_NATIVE", "shadow")
        native.differences.clear()
        same(run(True), want)
        assert native.differences["thumb_pool"] == 0
        if not missing:
            assert native.differences["thumb_measure"] == 0
    assert pick.presenter_faces({"faces": [{"t": 0.0}]}, None) == []


@built
def test_thumbnail_edge_estimates_and_final_foreground(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(12208)
    for _ in range(65):
        h, w = map(int, rng.integers(2, 120, 2))
        f = rng.random((h, w, 3), dtype=np.float32)
        alpha = rng.choice(np.array([0.0, 0.005, 0.02, 0.39, 0.95, 0.97, 1.0], np.float32), (h, w))
        inner = alpha >= 0.97
        y, x = np.nonzero((alpha > 0.005) & (alpha < 0.97))
        if len(x):
            pixels(kernels.estimates(f, inner, y, x), decontam._estimates_python(f, inner, y, x))
        alpha[:] = 0
        alpha[h // 5 :, w // 5 : 3 * w // 4] = 1
        alpha[:, ::17] = 0.43
        pixels(decontam._fallback(f, alpha, compiled=True), decontam._fallback(f, alpha))


@built
def test_thumbnail_ordered_lights_cast_curve_and_alpha(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(9605)
    for i in range(250):
        h, w = map(int, rng.integers(1, 68, 2))

        def plane(h=h, w=w):
            return rng.random((h, w), dtype=np.float32)

        def rgb(h=h, w=w):
            return rng.random((h, w, 3), dtype=np.float32)

        off = np.empty(0, np.float32)
        alpha = plane()
        alpha[::3] = 0
        alpha[1::3] = 1
        args = (rgb(), rgb(), alpha)
        pixels(kernels.over(*args), compositor._over_python(*args))
        canvas = rgb()
        layers = []
        for _ in range(1 + i % 4):
            x, y = int(rng.integers(w)), int(rng.integers(h))
            rgba = rng.integers(0, 256, (h - y, w - x, 4), np.uint8)
            layers.append(((x, y, w, h), rgba))
        pixels(kernels.glyphs(canvas, layers), compositor._glyphs_python(canvas.copy(), layers))
        args = (rgb(), [plane() for _ in range(1 + i % 3)], np.array([1.2, -0.03, 0.95], np.float32))
        pixels(kernels.plate(*args), compositor._plate_python(*args))
        args = (
            rgb(),
            alpha,
            plane(),
            plane(),
            plane() if i % 2 else off,
            plane() if i % 3 else off,
            rgb() if i % 3 else off,
            plane() if i % 5 else off,
            rng.random(12, dtype=np.float32),
        )
        pixels(kernels.light(*args), compositor._light_python(*args))
        params = np.array(
            [rng.uniform(-0.45, 0.5), rng.uniform(-2.5, 2.5), rng.uniform(-2.5, 2.5), rng.random() if i % 2 else -1, 0.55],
            np.float32,
        )
        args = (
            rgb() * [np.float32(100), np.float32(254), np.float32(254)] - np.array([0, 127, 127], np.float32),
            alpha,
            plane(),
            params,
        )
        pixels(kernels.grade(*args), compositor._grade_python(*args))


def _compare_render(brief, base, monkeypatch):
    want = compositor.render_brief(brief, base_dir=base)
    for mode in ("shadow", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        got = compositor.render_brief(brief, base_dir=base, compiled=True)
        same(got.metrics, want.metrics)
        assert got.image.size == want.image.size and got.image.tobytes() == want.image.tobytes()
        assert list(got.masks) == list(want.masks)
        for key in want.masks:
            pixels(got.masks[key], want.masks[key])


@built
def test_thumbnail_brief_crop_and_layer_instructions_for_both_sides(monkeypatch, tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    native.differences.clear()
    for i, size in enumerate(((640, 360), (480, 480), (384, 512))):
        one = replace(inputs, canvas=size)
        concept = _creative("left" if i % 2 else "right")
        if i:
            concept["lines"][0]["text"] = "ÉNERGIE 海岸 שקט طويل " * (3 * i)
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        first = assemble.assemble(concept, one)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        second = assemble.assemble(concept, one)
        same(asdict(first), asdict(second))
        assert first.brief["subject"]["crop"] == second.brief["subject"]["crop"]
        _compare_render(first.brief, one.workdir, monkeypatch)
    assert all(native.differences[k] == 0 for k in ("thumb_light", "thumb_grade", "thumb_over", "thumb_plate", "thumb_glyphs"))
    with pytest.raises(ValueError, match="no subject"):
        assemble.assemble(concept, replace(one, alpha=np.zeros_like(one.alpha)))
    first.brief["subject"]["placement"] = [-10000, -10000]
    for compiled in (False, True):
        with pytest.raises(compositor.BriefError, match="entirely outside"):
            compositor.render_brief(first.brief, base_dir=one.workdir, compiled=compiled)
    _synthetic_assets(tmp_path)
    panel = _brief("thumb_brief_screen_panel.json")
    panel["subject"]["retouch"]["enabled"] = False
    _compare_render(panel, tmp_path, monkeypatch)


def test_thumbnail_similar_shots_other_framing_and_private_read():
    from rushes.thumbs import pictures

    rng = np.random.default_rng(700)
    a, b, c = [rng.integers(0, 256, (14, 24, 3)).astype(np.float32) for _ in range(3)]
    previews = {0.0: a, 1.0: b, 2.0: a.copy(), 3.0: c}
    rows = [dict(t=float(i), shot=i, camera=0, close=False, total=0.8, id=f"候補 {i}") for i in range(4)]
    rows[1]["instead"] = (dict(total=0.76, close=True), b[:, ::-1])
    calls = []

    def review(row):
        calls.append(row["id"])
        return 0.3 if row["t"] == 3 else 1.0

    result = pictures.distinct(rows, previews, 3, 10, review)
    assert [r["id"] for r in result] == ["候補 0", "候補 1", "候補 3"]
    assert result[1]["close"] and result[1]["instead"] is None
    assert calls == ["候補 0", "候補 1", "候補 3"]


def test_thumbnail_independent_judge_rendered_score_and_cache(monkeypatch, tmp_path):
    from tests.test_thumbs_judge import _card
    from tests.test_thumbs_score import _candidate

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("a verifier loaded Blood"))
    image, layout = _candidate()
    assert score.score(image, layout, {"ocr": "off"})["total"] > 0
    verdict = judge.judge(
        [_card(tmp_path, "one"), _card(tmp_path, "two", total=0.3)], {"thumbnails": {"judge": {"provider": "none"}}}
    )
    assert verdict["best"] == 0
    modules = fingerprint_modules("rushes.stages.thumbnails")
    # cutout already uses picture.alpha, which has the loader in its key.
    assert "rushes.native.exact" not in modules and "rushes.native.thumbnails" not in modules
    assert "rushes.native" not in fingerprint_modules("rushes.thumbs.pick")


@built
def test_thumbnail_rejected_inputs_and_no_load_when_off(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert kernels.measure(np.ones((3, 2, 3), np.float32)) is None
    assert kernels.measure(np.full((3, 4, 4), np.nan, np.float32)) is None
    assert kernels.pool([1.0, 0.0], np.zeros((2, 4)), [], None, [0, 1], lambda _: False, 2) is None
    assert kernels.pool([1.0], np.zeros((1, 4)), [], None, [0], lambda _: False, 2**65) is None
    rgb = np.ones((4, 6, 3), np.float32)
    mask = rgb[..., 0]
    assert kernels.over(rgb, rgb[::-1], mask[1:]) is None
    assert kernels.glyphs(rgb, [((0, 0, 6, 4), np.zeros((3, 6, 4), np.uint8))]) is None
    assert kernels.plate(rgb, [mask] * 4, np.ones(3, np.float32)) is None
    assert kernels.grade(rgb, mask, mask, np.zeros(4, np.float32)) is None
    assert kernels.light(rgb, mask, mask, mask, mask, mask, rgb, mask, np.ones(13, np.float32)) is None
    assert kernels.estimates(rgb, mask > 0, np.array([1, 1]), np.array([1, 1])) is None
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("loaded when off"))
    monkeypatch.setattr(pick, "grab_many", lambda _, ts, *a, **kw: (([t], np.uint8(rgb)) for t in ts))
    assert pick.cheap_preselect(Path("take.mov"), [(1.0, i / 10) for i in range(64)], [], [], 3, compiled=True)[0]


def test_thumbnail_library_switch_errors(monkeypatch):
    rgb = np.ones((4, 6, 3), np.float32)
    mask = rgb[..., 0]
    modes(monkeypatch, "thumb_measure", lambda: kernels.measure(rgb))
    modes(monkeypatch, "thumb_pool", lambda: kernels.pool([1.0], np.zeros((1, 4)), [], None, [0], lambda _: False, 2))
    modes(
        monkeypatch, "thumb_light", lambda: kernels.light(rgb, mask, mask, mask, mask, mask, rgb, mask, np.ones(12, np.float32))
    )
    modes(monkeypatch, "thumb_plate", lambda: kernels.plate(rgb, [mask], np.ones(3, np.float32)))
    modes(monkeypatch, "thumb_glyphs", lambda: kernels.glyphs(rgb, [((0, 0, 2, 2), np.zeros((2, 2, 4), np.uint8))]))
    modes(monkeypatch, "thumb_grade", lambda: kernels.grade(rgb, mask, mask, np.zeros(5, np.float32)))
    modes(monkeypatch, "thumb_over", lambda: kernels.over(rgb, rgb, mask))
    modes(monkeypatch, "thumb_estimates", lambda: kernels.estimates(rgb, mask > 0, np.array([1]), np.array([1])))
