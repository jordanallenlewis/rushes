"""A video and its cover can use different models for the same job."""

import json

import pytest
from PIL import Image

from rushes import model_choices, model_decision
from rushes.engines import matte_birefnet, matte_mediapipe
from rushes.engines.matte import fake_engine
from rushes.engines.ports import BoundEngine, EngineError
from rushes.pipeline import StageFailed, load_stages, run_stage
from rushes.stages import thumbnails
from rushes.thumbs import cutout

from .conftest import has_ffmpeg
from .test_thumbs import _small_ctx


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setattr(matte_birefnet.birefnet, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr(matte_mediapipe.mediapipe_matte, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr(matte_birefnet, "missing_model", lambda model, backend: None)


def choose(job, variant):
    m = next(m for m in model_choices.catalogue() if m.job == job and m.variant == variant)
    model_choices.save(job, m, "local")
    return m


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_thumbnail_cutout_runs_the_selected_model(ctx_factory, tmp_path, monkeypatch):
    """The real stage writes and reads back the result of a weightless engine doing the same cut-out."""
    video = choose("matte", "selfie")
    photo = choose("thumbnail", "general-lite")
    ctx = _small_ctx(
        ctx_factory,
        tmp_path,
        True,
        **{
            "matte.enabled": True,
            "thumbnails.count": 1,
            "thumbnails.style": "face",
            "hardware.threads": 2,
        },
    )
    ran = []

    def run(req, engine_ctx):
        ran.append(engine_ctx.params["model"])
        return fake_engine().run(req, engine_ctx)

    monkeypatch.setattr(matte_birefnet.birefnet, "fn", run)
    monkeypatch.setattr(thumbnails, "pick_frame_scores", lambda *a, **kw: [{"t": 1.0}])
    assert run_stage(ctx, load_stages()["thumbnails"])
    card = json.loads(ctx.o("thumbnails.json").read_text())["items"][0]
    assert ran == [photo.variant]
    assert card["cutout"]["engine"] == photo.engine
    assert card["cutout"]["model"] == photo.variant
    assert ctx.p("matte.engine") == video.engine and ctx.p("matte.params.mediapipe_model") == video.variant
    record = ctx.state["stages"]["thumbnails"]["engines"][0]
    assert (record["model_id"], record["model_revision"]) == (photo.model, photo.revision)


def test_explicit_variant_and_disabled_video(ctx_factory):
    choose("thumbnail", "selfie")
    ctx = ctx_factory(**{"thumbnails.count": 1, "thumbnails.style": "face", "matte.params.model": "general-lite"})
    matte, why = thumbnails._cutout_engine(ctx)
    assert not why and matte.manifest.id == "matte/birefnet"
    assert thumbnails._thumbnail_matte_params(ctx, matte)["cpu"]["model"] == "general-lite"
    assert not ctx.p("matte.enabled")
    other = ctx_factory(**{"thumbnails.count": 1, "thumbnails.style": "face"})
    matte, why = thumbnails._cutout_engine(other)
    assert not why and matte.manifest.id == "matte/mediapipe"
    assert thumbnails._thumbnail_matte_params(other, matte)["cpu"]["mediapipe_model"] == "selfie"


def test_video_edge_choice_leaves_the_independent_still_pass_alone(ctx_factory):
    ctx = ctx_factory(**{"matte.params.model": "portrait", "matte.params.edge": "best"})
    matte = BoundEngine(matte_birefnet.birefnet, ("cpu",))
    assert matte.params(ctx)["edge"] == "best"
    assert "edge" not in thumbnails._thumbnail_matte_params(ctx, matte)["cpu"]
    assert "matte.params.edge" not in thumbnails._key_values(ctx, {"matte.params.edge": "best"})


def test_changed_choice_is_not_replaced_and_revision_is_in_picture_key(ctx_factory, tmp_path):
    m = choose("thumbnail", "selfie")
    profile = {"thumbnails.count": 1, "thumbnails.style": "face"}
    ctx = ctx_factory(**profile)
    frame = tmp_path / "frame.dat"
    frame.write_bytes(b"frame")
    bound, _ = thumbnails._cutout_engine(ctx)

    def key():
        return cutout._cache_key(frame, bound, None, {"model_material": model_decision.material(ctx.profile, "thumbnail")})

    before = key()
    pin = ctx.profile.model_decisions["thumbnail"]
    pin["computer"] = "another"
    assert key() == before
    pin["revision"] = "old"
    assert key() != before
    path = model_choices.path()
    path.write_text(path.read_text().replace(m.revision, "old"))
    with pytest.raises(StageFailed, match="changed"):
        thumbnails._cutout_engine(ctx_factory(**profile))


def test_no_smaller_model_on_busy_retry(monkeypatch, tmp_path):
    ran = []

    def run(req, ctx):
        ran.append((ctx.backend, ctx.params["model"]))
        if ctx.backend != "cpu":
            raise EngineError("oom", "no room")
        return "made"

    engine = matte_birefnet.birefnet
    monkeypatch.setattr(engine, "fn", run)
    bound = BoundEngine(engine, ("remote:cuda", "cpu"))
    params = {b: {"model": "hr-matting"} for b in bound.backends}
    assert cutout._run_matte(bound, tmp_path / "clip", tmp_path, params, pinned=True) == ("made", "cpu")
    assert ran == [("remote:cuda", "hr-matting"), ("cpu", "hr-matting")]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_cutout_without_supplied_face_uses_selected_detector(monkeypatch, tmp_path):
    frame = tmp_path / "still.png"
    Image.new("RGB", (128, 96)).save(frame)
    bound = BoundEngine(fake_engine(), ("cpu",))
    ran = []

    def detect(image, *, engine):
        ran.append(engine)
        return []

    monkeypatch.setattr(cutout, "detect_faces", detect)
    for detector in ("face/yunet", "face/yunet", "face/mediapipe"):
        items = cutout.cached_cutouts([frame], bound, tmp_path / "cache", face_boxes=[None], face_material={"engine": detector})
        assert items[0][1]["face_engine"] == detector
    assert ran == ["face/yunet", "face/mediapipe"]


def test_video_cache_depends_on_the_revision_not_the_computer(ctx_factory, tmp_path, monkeypatch):
    from .test_range_cache import FramesReq, FramesRes

    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    choose("matte", "selfie")
    ctx = ctx_factory(**{"matte.enabled": True})
    ctx.stage = "matte"
    bound = ctx.engines.select("matte")
    source = ctx.take / "video"
    source.write_bytes(b"rush")
    request = FramesReq(source, 0, 10, 25)
    ran = []

    def run(req, engine_ctx):
        ran.append(engine_ctx.params["mediapipe_model"])
        out = engine_ctx.scratch / "frames.json"
        out.write_text(json.dumps(list(range(req.f0, req.f1))))
        return FramesRes(out, req.f1 - req.f0)

    monkeypatch.setattr(matte_mediapipe.mediapipe_matte, "fn", run)
    bound.run(request, ctx)
    pin = ctx.profile.model_decisions["matte"]
    pin["computer"] = "another"
    bound.run(request, ctx)
    assert ran == ["selfie"]
    pin["revision"] = "different"
    bound.run(request, ctx)
    assert ran == ["selfie", "selfie"]
