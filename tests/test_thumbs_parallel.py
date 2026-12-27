"""Independent picture work shares the stage CPU and memory allocation."""

from threading import Barrier

from rushes.thumbs import cutout


def test_parallel_pictures_fit_memory_and_keep_slot_order():
    assert cutout.picture_workers(8, 1, 3840 * 2160) == 1
    assert cutout.picture_workers(1, 32, 3840 * 2160) == 1
    workers = cutout.picture_workers(2, 16, 3840 * 2160)
    assert workers == 2
    together = Barrier(2, timeout=120)

    def render(index):
        together.wait()
        return index

    assert list(cutout.picture_map(render, [2, 1], workers)) == [2, 1]


def test_cutout_gpu_lane_reports_actual_work():
    assert cutout.cutout_lane("remote:cuda") == "remote GPU (cut-out)"
    assert cutout.cutout_lane("cuda") == "local GPU (cut-out)"
    assert not cutout.cutout_lane("cpu")


def test_rim_interpolates_only_the_edge_with_the_original_zoom_coordinates():
    import numpy as np
    from scipy import ndimage as ndi

    small = np.random.default_rng(7).random((33, 47, 3), dtype=np.float32)
    shape = (162, 231)
    y, x = np.nonzero(np.indices(shape)[0] % 29 == 0)
    full = np.stack([ndi.zoom(c, (162 / 33, 231 / 47), order=1) for c in small.transpose(2, 0, 1)], -1)
    np.testing.assert_array_equal(cutout.rim_samples(small, shape, y, x), full[y, x])


def test_parallel_layouts_match_serial_jpegs_gates_and_rank(ctx_factory, tmp_path, monkeypatch):
    import json
    from pathlib import Path

    import pytest

    from rushes.stages import thumbnails as stage

    from .conftest import has_ffmpeg
    from .test_thumbs import _picked, _stage_ctx

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    ctx = _stage_ctx(ctx_factory, tmp_path, True, **{"thumbnails.min_phash_distance": 0})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    monkeypatch.setattr(stage, "_cutout_engine", lambda _: (None, "no matte"))
    monkeypatch.setattr(stage, "pick_frame_scores", lambda *a, **k: [_picked(t) for t in (1.0, 4.0, 7.0)])

    def render(workers):
        monkeypatch.setattr(stage, "picture_workers", lambda *_: workers)
        stage.thumbnails(ctx)
        cards = json.loads(ctx.o("thumbnails.json").read_text())["items"]
        assert len(cards) == 3
        return [(Path(c["file"]).read_bytes(), c["gate_results"], c["gates"], c["score"]["rank"]) for c in cards]

    assert render(1) == render(2)


def test_cutout_announces_each_backend_before_work_and_explains_cpu_retry(tmp_path, monkeypatch):
    from rushes.engines.matte import fake_engine
    from rushes.engines.ports import BoundEngine, EngineError

    events = []
    engine = fake_engine("disc", id="matte/fake-lane")
    bound = BoundEngine(engine, ("cuda", "cpu"))

    def run(req, ctx):
        events.append(f"run {ctx.backend} {req.f1}")
        if ctx.backend == "cuda":
            raise EngineError("oom", "no memory")
        return object()

    monkeypatch.setattr(engine, "run", run)
    monkeypatch.setattr(cutout, "log", events.append)
    _, backend = cutout._run_matte(bound, tmp_path / "clip", tmp_path, frames=3, on_backend=events.append)
    assert backend == "cpu"
    assert events[:2] == ["cuda", "run cuda 3"]
    assert "no memory" in events[2]
    assert events[3:] == ["cpu", "run cpu 3"]


def test_a_worker_too_small_for_the_large_model_cuts_out_with_the_smaller_one(tmp_path, monkeypatch):
    """The 2048 px model did not fit a 16 GB card, and three stills then took minutes on this computer's processor with
    the 1024 px model the card runs in seconds."""
    from types import SimpleNamespace

    from rushes.engines.ports import EngineError

    ran, asked, said = [], [], []

    def bound(fails):  # noqa: ANN001, ANN202
        def run(req, ctx):  # noqa: ANN001, ANN202
            ran.append((ctx.backend, ctx.params["model"]))
            asked.append(ctx.must_fit)
            if fails(ctx):
                raise EngineError(fails.kind, "no")
            return "made"

        engine = SimpleNamespace(run=run, warn=said.append)
        return SimpleNamespace(
            engine=engine, backends=("remote:cuda", "cpu"), backend="remote:cuda", manifest=SimpleNamespace(id="m")
        )

    def too_large(ctx) -> bool:  # noqa: ANN001
        return ctx.params["model"] == "hr-matting"

    def asleep(ctx) -> bool:  # noqa: ANN001
        return ctx.backend != "cpu"

    too_large.kind, asleep.kind = "oom", "unavailable"
    params = {"remote:cuda": {"model": "hr-matting"}, "cpu": {"model": "portrait"}}
    assert cutout._run_matte(bound(too_large), tmp_path / "clip", tmp_path, params, frames=3) == ("made", "remote:cuda")
    assert ran == [("remote:cuda", "hr-matting"), ("remote:cuda", "portrait")]
    assert params["remote:cuda"]["model"] == "portrait"  # the record names the model that ran
    assert asked == [True, False] and not said  # only the large one is refused when it does not fit
    ran.clear()
    params["remote:cuda"] = {"model": "hr-matting"}
    assert cutout._run_matte(bound(asleep), tmp_path / "clip", tmp_path, params, frames=3)[1] == "cpu"
    assert ran == [("remote:cuda", "hr-matting"), ("cpu", "portrait")]
    assert len(said) == 1 and "this computer's processor" in said[0]  # the run says why
