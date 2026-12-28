"""#992: a piece that starts a frame inside a title card gets its cut-out, depth and blur from the person, not the card."""

from __future__ import annotations

import types
from dataclasses import replace

import numpy as np
import pytest

from rushes import holds
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.depth import DEPTH
from rushes.engines.depth import fake_engine as fake_depth_engine
from rushes.engines.matte import MATTE, read_alpha, run_matte
from rushes.engines.matte import fake_engine as fake_matte_engine
from rushes.engines.ports import FnEngine
from rushes.pipeline import load_stages, run_stage

from . import test_bokeh as tb
from .conftest import has_ffmpeg
from .test_bokeh import user_cache  # noqa: F401 - its own cache folder

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
FPS, W, H = tb.FPS, tb.W, tb.H
CARD = 10  # the recording shows a title card on frames 0-9, then the person
N = 40


def _picture(i: int) -> tuple[np.ndarray, np.ndarray]:
    if i >= CARD:
        return tb._frame(i - CARD)
    card = np.full((H, W, 3), 12, np.uint8)
    card[30:60, 20:140] = (225, 60, 60)  # a red box with a pale line in it: the model half believes in it
    card[42:48, 40:120] = (230, 200, 200)
    return card, np.zeros((H, W))


@pytest.fixture
def asked():
    """Engines that look at the picture: the matte is what is red, half see-through where it is pale. ``asked`` collects
    the frame ranges they were given."""
    seen = {"matte": [], "depth": []}

    def infer(rgb):
        r, g = rgb[..., 0].astype(np.float32), rgb[..., 1].astype(np.float32)
        return np.clip((r - g) / 150.0, 0.0, 1.0)

    def matte(req, ctx):
        seen["matte"].append((req.f0, req.f1))
        return run_matte(req, ctx, infer, work_width=W)

    plain = fake_depth_engine("depth/red")

    def depth(req, ctx):
        seen["depth"].append((req.f0, req.f1))
        return plain.run(req, ctx)

    # no lead: the ranges are the pieces' own frames
    engine = FnEngine(replace(fake_matte_engine().manifest, id="matte/red", overlap_s=0.0), matte)
    MATTE.register(engine)
    DEPTH.register(FnEngine(plain.manifest, depth))
    yield seen
    MATTE._engines.pop("matte/red", None)
    DEPTH._engines.pop("depth/red", None)


def _take(ctx_factory, tmp_path, first: int, last: int = N, hold=None, **values):  # noqa: ANN001
    main = tb._clip(tmp_path / "take.mkv", N, frame=_picture)
    vals = {"matte.enabled": True, "matte.engine": "matte/red", "matte.stride": 1, "matte.params.temporal": 0.0} | values
    span = (first / FPS, last / FPS)
    ctx, edl = tb._ctx(ctx_factory, main, N / FPS, [span], face=lambda t: t >= CARD / FPS - 1e-9, matte=False, **vals)
    doc = read_artifact(ctx.w("analysis.json"), "analysis")
    doc["rushes"]["main"]["scenes"] = [{"t": CARD / FPS, "frame": CARD, "score": 0.5}]
    write_artifact(ctx.w("analysis.json"), "analysis", doc)
    if hold is None:
        holds.mark_holds(edl["pieces"], FPS, [CARD / FPS], doc["rushes"]["main"]["faces"])
    else:
        edl["pieces"][0]["hold"] = hold
    write_artifact(ctx.w("edl.json"), "edl", edl)
    return ctx, edl["pieces"][0]


def _run(ctx, *names):
    for name in names:
        assert run_stage(ctx, load_stages()[name], force=True)


def _check(ctx):
    docs = {"work/matte.json": ("matte.json", "matte"), "work/edl.json": ("edl.json", "edl")}
    art = lambda path, name=None, default=None: read_artifact(ctx.w(docs[path][0]), docs[path][1]) if path in docs else default  # noqa: E731
    from rushes.stages import qa

    r = types.SimpleNamespace(ctx=ctx, art=art, gates={}, info={})
    qa.interior_alpha_family(r)
    return r


@pytest.mark.parametrize("torch_device", [False, True])
def test_the_first_frame_of_the_blur_is_the_still_on_every_device(ctx_factory, tmp_path, asked, monkeypatch, torch_device):
    """The flat blur, made by numpy or by the graphics-card code (here on PyTorch's processor device)."""
    if torch_device:
        torch = pytest.importorskip("torch")
        from rushes.stages import bokeh as stage_module

        monkeypatch.setattr(stage_module, "_planned_device", lambda _ctx: torch.device("cpu"))
        monkeypatch.setattr(stage_module, "_holds", lambda *_a: False)  # so the file is checked against the held frames
    ctx, _ = _take(ctx_factory, tmp_path, CARD - 2, **{"bokeh.grain": False})
    _run(ctx, "matte", "bokeh")
    planes = tb._yuv(ctx.w("bokeh") / "0000.mkv", 3)
    assert all(np.array_equal(planes[k][c], planes[2][c]) for k in (0, 1) for c in range(3))
    rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
    assert rec["frames_on"] == ("torch:cpu" if torch_device else "cpu") and rec["subject_changed"] == 0


@pytest.mark.parametrize("inside", [1, 4])
def test_a_piece_that_starts_inside_a_card_gets_the_persons_cut_out_and_blur(ctx_factory, tmp_path, asked, inside):
    ctx, piece = _take(ctx_factory, tmp_path, CARD - inside, **{"depth.engine": "depth/red"})
    assert piece["hold"] == [[0, inside]]
    _run(ctx, "matte", "bokeh")
    assert asked["matte"] == [(CARD, N)] and asked["depth"] == [(CARD, N)]  # nobody was asked about the card
    alpha = list(read_alpha(ctx.w("matte") / "0000.mkv"))
    assert len(alpha) == N - CARD + inside
    person = tb._frame(0)[1]
    for k in range(inside):
        assert np.array_equal(alpha[k], alpha[inside])
        assert np.abs((alpha[k] >= 0.5) ^ (person >= 0.5)).mean() < 0.01
    planes = tb._yuv(ctx.w("bokeh") / "0000.mkv", inside + 1)
    assert len(planes) == inside + 1
    for k in range(inside):  # the same picture, apart from the grain drawn anew on every frame
        assert np.abs(planes[k][0].astype(float) - planes[inside][0]).mean() < 4
        assert all(np.array_equal(planes[k][c], planes[inside][c]) for c in (1, 2))
    rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
    assert rec["frames"] == N - CARD + inside and rec["subject_changed"] == 0
    r = _check(ctx)
    assert r.gates["matte_interior_dips"], r.info


def test_a_short_held_piece_between_two_face_samples_gets_its_cut_out(ctx_factory, tmp_path, asked):
    """Two frames of the person after three held ones: the only sample in the piece shows the card (#992)."""
    ctx, _ = _take(ctx_factory, tmp_path, CARD - 3, CARD + 2, hold=[[0, 3]])
    _faces(ctx, (CARD / FPS - 0.05, None), (CARD / FPS + 0.15, [0.4, 0.1, 0.2, 0.3]))
    _run(ctx, "matte")
    piece = read_artifact(ctx.w("matte.json"), "matte")["pieces"]["0000"]
    assert "skipped" not in piece and asked["matte"] == [(CARD, CARD + 2)]


def _faces(ctx, *samples):
    doc = read_artifact(ctx.w("analysis.json"), "analysis")
    doc["rushes"]["main"]["faces"] = [{"t": t, "box": box, "frontal": box is not None} for t, box in samples]
    write_artifact(ctx.w("analysis.json"), "analysis", doc)
    return doc["rushes"]["main"]


@pytest.mark.parametrize(("card", "person"), [(3, 2), (5, 1)])
def test_a_short_held_piece_gets_its_blur_with_its_cut_out(ctx_factory, tmp_path, asked, card, person):
    """The same few frames in every stage: a cut-out without the blur is a sharp background for a moment (#992)."""
    ctx, _ = _take(ctx_factory, tmp_path, CARD - card, CARD + person, hold=[[0, card]])
    near = CARD / FPS
    _faces(ctx, (near - 0.05, None), (near + 0.15, [0.4, 0.1, 0.2, 0.3]))
    _run(ctx, "matte", "bokeh")
    for name in ("matte", "bokeh"):
        rec = read_artifact(ctx.w(f"{name}.json"), name)["pieces"]["0000"]
        assert "skipped" not in rec and rec["frames"] == card + person, name
    assert len(tb._yuv(ctx.w("bokeh") / "0000.mkv", card + person)) == card + person


@pytest.mark.parametrize("layer", ["exposure", "type"])
def test_exposure_and_type_start_on_the_same_half_frame(layer, monkeypatch):
    from rushes import exposure_match
    from rushes.stages import spokentype
    from rushes.timeline import Piece

    piece = Piece("main", 0.8, 1.8, 0, 1, 0, 30)
    if layer == "exposure":
        assert exposure_match._source_runs(piece, "main", 0.15, 30) == [(0, 28, 30, False)]
    else:
        under = types.SimpleNamespace(pieces=[piece], off=0.15, fps=30, rush=None, tail=0)
        starts = []
        monkeypatch.setattr(spokentype, "decode_range", lambda path, start, *a, **kw: starts.append(start) or [])
        list(spokentype.Under.colours(under, 0, 1, (2, 2)))
        assert starts == [28]


def test_picture_layers_agree_at_half_a_frame(ctx_factory, tmp_path, asked):
    """(0.8 + 0.15) * 30 is exactly 28.5. Starting at 29 would put the last frame beyond the two allowed clones."""
    ctx, _ = _take(ctx_factory, tmp_path, 24, 38, hold=[], **{"skin.enabled": True, "depth.engine": "depth/red"})
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", ing | {"offsets": {"main": 0.15}})
    _faces(ctx, (0.9, None))
    for name in ("matte", "skin", "bokeh"):
        _run(ctx, name)
        rec = read_artifact(ctx.w(f"{name}.json"), name)["pieces"]["0000"]
        assert rec["src"] == [28, 42] and "no face" in rec["skipped"], (name, rec)


def test_every_stage_asks_the_same_about_a_face_in_a_held_piece(ctx_factory, tmp_path, asked):
    """Blur and skin go by the picture the render shows, as the cut-out does."""
    from rushes.stages.matte import _shows_face
    from rushes.timeline import load_pieces

    ctx, _ = _take(ctx_factory, tmp_path, CARD - 3, CARD + 2, hold=[[0, 3]], **{"skin.enabled": True})
    near, box = CARD / FPS, [0.4, 0.1, 0.2, 0.3]
    track = _faces(ctx, (near - 0.05, None), (near + 0.15, box))
    _run(ctx, "skin")  # without its models here it gives another reason
    rec = read_artifact(ctx.w("skin.json"), "skin")["pieces"]["0000"]
    assert "no face" not in str(rec.get("skipped"))
    piece, _, offset = load_pieces(ctx, "main")[0]
    assert _shows_face(track, piece, 0, 5, FPS, offset) and _shows_face(track, piece, 0, 3, FPS, offset)
    piece = replace(piece, hold=())
    assert _shows_face(track, piece, 0, 5, FPS, offset) is False  # nothing is held: the samples in the piece decide
    assert _shows_face(None, piece, 0, 5, FPS, offset) is None


@pytest.mark.parametrize("fps", [25.0, 30.0, 50.0, 60.0])
@pytest.mark.parametrize("own", [2, 3, 5])
def test_the_person_before_a_card_is_found_wherever_the_samples_lie(fps, own):
    """A few frames of the person, then the card: every sample of the person has a face, and one of them is always near enough."""
    from rushes.stages.matte import _shows_face
    from rushes.timeline import from_dicts

    for cut in 5 + np.arange(200) * 0.00173:
        first = int(np.ceil(cut * fps)) - own
        track = {
            "face_engine": "x",
            "scenes": [{"t": float(cut)}],
            "faces": [{"t": t / 5, "box": [0.4, 0.1, 0.2, 0.3] if t / 5 < cut else None} for t in range(40)],
        }
        frames = own + 7
        piece = {"src0": first / fps, "src1": (first + frames) / fps, "out0": 0.0, "out1": frames / fps, "f0": 0, "f1": frames}
        p = from_dicts([piece | {"hold": [[own, frames]]}])[0]
        assert _shows_face(track, p, 0, frames, fps, 0.0), cut


@pytest.mark.parametrize("held", [True, False])
def test_the_card_over_b_roll_is_drawn_from_a_short_held_piece(ctx_factory, tmp_path, asked, monkeypatch, held):
    """The person is in the picture the piece shows, though the only face sample inside it is the title card's."""
    from rushes.stages import camoverlay as stage_module

    hold = [[0, 5]] if held else []
    ctx, _ = _take(
        ctx_factory,
        tmp_path,
        CARD - 5,
        CARD + 1,
        hold=hold,
        **{"camoverlay.enabled": True, "camoverlay.style": "rounded", "render.width": 1280, "render.height": 720},
    )
    _faces(ctx, (CARD / FPS - 0.05, None), (CARD / FPS + 0.15, [0.4, 0.1, 0.2, 0.3]))
    span = {"id": "broll:x", "layout": "screen+cam", "f0": 0, "f1": 6, "out0": 0.0, "out1": 6 / FPS}
    monkeypatch.setattr(stage_module, "load_spans", lambda _ctx: [span | {"clip": str(tmp_path / "take.mkv")}])
    load_stages()["camoverlay"].fn(ctx)
    rec = read_artifact(ctx.w("camoverlay.json"), "camoverlay")["pieces"]["broll:x"]
    assert ("no face" in str(rec.get("skipped"))) is not held, rec


@pytest.mark.parametrize("face_after", [False, True])
def test_a_held_piece_without_a_person_is_still_skipped(ctx_factory, tmp_path, asked, face_after):
    """A hold over damaged frames in a screen recording; a face in the next shot is not this one's."""
    ctx, _ = _take(ctx_factory, tmp_path, 2, 7, hold=[[1, 2]])
    _faces(ctx, (0.0, None), (0.2, None), (CARD / FPS, [0.4, 0.1, 0.2, 0.3] if face_after else None))
    _run(ctx, "matte")
    assert "no face" in read_artifact(ctx.w("matte.json"), "matte")["pieces"]["0000"]["skipped"] and asked["matte"] == []


def test_the_blur_is_the_one_of_a_piece_that_starts_on_the_scene(ctx_factory, tmp_path, asked):
    """The card reaches neither the clean plate, nor the noise measure, nor the checks."""
    recs, last = [], []
    for name, first in (("a", CARD - 3), ("b", CARD)):
        folder = tmp_path / name
        folder.mkdir()
        ctx, _ = _take(ctx_factory, folder, first, **{"bokeh.grain": False})
        _run(ctx, "matte", "bokeh")
        recs.append(read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"])
        last.append(tb._yuv(ctx.w("bokeh") / "0000.mkv", 1, start=N - 1 - first)[0][0].astype(float))
    assert recs[0]["plate"] == recs[1]["plate"]
    assert recs[0]["band_bad_share"] == recs[1]["band_bad_share"] and abs(recs[0]["halo"] - recs[1]["halo"]) < 0.02
    assert np.abs(last[0] - last[1]).mean() < 1.0


@pytest.mark.parametrize("hold", [[[2, 26]], [[0, 20]]])
def test_the_noise_is_not_measured_on_a_repeated_still(hold):
    """Two equal pictures have no noise between them: the blur would get no grain beside a grainy person."""
    from rushes.stages.bokeh import _sample_plan

    order = holds.donors(28, hold)
    static, picks, gpicks = _sample_plan(28, {"static": [True] * 28, "hold": hold})
    assert picks and gpicks and all(i == 0 or order[i] != order[i - 1] for i in picks | gpicks)
    assert static == [True] * 28  # the camera still stands


def test_a_card_inside_or_after_the_speech_takes_the_still_before_it(ctx_factory, tmp_path, asked):
    ctx, _ = _take(ctx_factory, tmp_path, CARD + 2, hold=[[5, 9], [24, 28]])
    _run(ctx, "matte", "bokeh")
    assert asked["matte"] == [(CARD + 2, CARD + 2 + 24)]
    alpha = list(read_alpha(ctx.w("matte") / "0000.mkv"))
    assert len(alpha) == N - CARD - 2
    assert all(np.array_equal(alpha[k], alpha[4]) for k in range(5, 9))
    assert all(np.array_equal(alpha[k], alpha[23]) for k in range(24, 28))
    assert not np.array_equal(alpha[9], alpha[4])


def test_the_check_looks_at_the_held_picture_and_still_finds_a_hole_there(ctx_factory, tmp_path, asked):
    """qa with skin's camera pictures: the first of them is the card, and the edit never shows it."""
    from rushes.engines.matte import write_alpha

    ctx, _ = _take(ctx_factory, tmp_path, CARD - 1)
    _run(ctx, "matte")
    ctx.w("skin").mkdir(parents=True, exist_ok=True)
    tb._ff("-i", tmp_path / "take.mkv", "-vf", f"trim=start_frame={CARD - 1},setpts=PTS-STARTPTS", "-c:v", "ffv1",
           ctx.w("skin") / "0000.mkv")  # fmt: skip
    assert _check(ctx).gates["matte_interior_dips"]
    path = ctx.w("matte") / "0000.mkv"
    alpha = [a.copy() for a in read_alpha(path)]
    cy, cx = H // 2, 40
    for k in (0, 1):
        alpha[k][cy - 4 : cy + 4, cx - 4 : cx + 4] = 0.45
    write_alpha(path, alpha, (W, H), FPS)
    r = _check(ctx)
    assert not r.gates["matte_interior_dips"]
    assert r.info["matte_interior_dips"]["failures"][0]["source_frame"] == CARD
    assert r.info["matte_interior_dips"]["failures"][0]["frame"] == 0


@pytest.mark.parametrize("end", [False, True])
@pytest.mark.parametrize(("length", "gradient"), [(3, False), (13, False), (13, True)])
def test_a_short_card_between_samples_is_held_and_checked(ctx_factory, tmp_path, end, length, gradient):
    from rushes.stages import cut, qa

    def picture(i):
        in_card = 77 <= i < 77 + length if end else 13 - length <= i < 13
        rgb, alpha = _picture(0 if in_card else CARD)
        if gradient and in_card:
            rgb += (np.arange(H, dtype=np.uint8) // 2)[:, None, None]
        return rgb, alpha

    main = tb._clip(tmp_path / "brief.mkv", 90, frame=picture)
    span = (0.1, 78 / FPS) if end else (12 / FPS, 2.9)

    def face(t):
        return length == 3 or (t < 2.6 if end else t >= 0.4)

    ctx, edl = tb._ctx(ctx_factory, main, 3, [span], face=face, matte=False)
    pieces = edl["pieces"]

    run = qa.QARun(ctx=ctx, Q={}, master=main, probe={})
    run._arts["work/edl.json"] = edl
    qa.scene_cut_in_piece_gate(run)
    assert run.gates.get("scene_cut_in_piece") is False
    assert run.info["scene_cut_in_piece"][0]["frames"] == 1
    cut.hold_foreign_shots(ctx, pieces, FPS)
    assert pieces[0].get("hold") == ([[74, 75]] if end else [[0, 1]])
    qa.scene_cut_in_piece_gate(run)
    assert run.gates["scene_cut_in_piece"]


def test_a_piece_whose_hold_changes_is_blurred_again(ctx_factory, tmp_path, asked):
    """The blur kept from a run without the hold holds the card's picture."""
    ctx, piece = _take(ctx_factory, tmp_path, CARD - 2, **{"bokeh.grain": False})
    _run(ctx, "matte")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", edl | {"pieces": [{k: v for k, v in edl["pieces"][0].items() if k != "hold"}]})
    _run(ctx, "bokeh")
    first = tb._yuv(ctx.w("bokeh") / "0000.mkv", 1)[0][0].copy()
    write_artifact(ctx.w("edl.json"), "edl", edl)
    _run(ctx, "bokeh")
    planes = tb._yuv(ctx.w("bokeh") / "0000.mkv", 3)
    assert not np.array_equal(planes[0][0], first) and np.array_equal(planes[0][0], planes[2][0])


def test_the_measurements_of_a_held_matte_look_at_the_still(tmp_path, monkeypatch):
    from rushes.stages import matte as stage_module

    main = tb._clip(tmp_path / "take.mkv", N, frame=_picture)
    held = stage_module._Shown(CARD, CARD + 20, tuple([0] * 3 + list(range(20))))
    asked = []
    real = stage_module.decode_range
    monkeypatch.setattr(stage_module, "decode_range", lambda p, a, b, *r, **k: asked.append((a, b)) or real(p, a, b, *r, **k))
    # the search for lost parts
    window = stage_module._DropoutWindow(main, CARD - 3, FPS, 2, held=held)
    whole = [tb._frame(k)[1].astype(np.float32) for k in held.order]
    lost = whole[1].copy()
    lost[: H // 2] = 0  # the upper half, on a frame that shows the still
    for k, a in enumerate(whole):
        window.append(lost if k == 1 else a)
    assert [d["frame"] for d in window.finish()["dropouts"]] == [1]
    assert asked and min(a for a, _ in asked) == CARD  # never the card
    # the samples for fixed objects in front of the person
    work = [(0, "0000", 0, None, CARD - 3, CARD - 3)]
    seen = stage_module._foreground_source_samples(main, work, {"0000": {1, 5}}, FPS, {"0000": held})
    want = [next(real(main, CARD + k, CARD + k + 1, FPS)) for k in (0, 2)]
    assert all(np.array_equal(x, y) for x, y in zip(seen, want, strict=True))
    # a still does not move, whatever the camera does in that second
    moving = {"activity": [{"t": 0.0, "value": 0.5}], "scenes": [], "faces": []}
    static, face = held.flags(moving, FPS, 0.0)
    assert static == [False, True, True, True] + [False] * 19 and all(face)


def test_a_separate_camera_is_never_held(ctx_factory, tmp_path, asked):
    """A still of a camera file is picked where it is shown (`holds.held_sources`): its cut-out keeps every frame of its own."""
    ctx, _ = _take(ctx_factory, tmp_path, CARD + 2, hold=[[0, 5]])
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][0]["cam_hold"] = [[0, 3]]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", ing | {"cam": ing["main"]})
    doc = read_artifact(ctx.w("analysis.json"), "analysis")
    doc["rushes"]["cam"] = doc["rushes"]["main"]
    write_artifact(ctx.w("analysis.json"), "analysis", doc)
    from rushes.stages.matte import _Shown
    from rushes.timeline import load_pieces

    assert load_pieces(ctx, "cam")[0][0].hold == ((0, 3),)  # its own, not that of the main picture
    from rushes.stages import matte as stage_module

    whole = [{"piece": 0, "f0": 0, "f1": N - CARD - 2, "consumers": ["bokeh"]}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(stage_module, "_scope_ranges", lambda *a: whole)
        _run(ctx, "matte")
    assert asked["matte"] == [(CARD + 2, N)] and _Shown.of(load_pieces(ctx, "cam")[0][0], 0, 28, CARD + 2) is not None


def test_a_part_of_a_piece_knows_the_still_outside_it():
    from rushes.stages.matte import _Shown
    from rushes.timeline import from_dicts

    p = from_dicts([{"src0": 1.0, "src1": 2.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30, "hold": [[0, 4], [20, 24]]}])[0]
    assert _Shown.of(p, 0, 3, 100) == _Shown(104, 105, (0, 0, 0))  # wholly on the card: only the still is asked for
    assert _Shown.of(p, 2, 6, 102) == _Shown(104, 106, (0, 0, 0, 1))
    assert _Shown.of(p, 22, 26, 122) == _Shown(119, 126, (0, 0, 5, 6))
    assert _Shown.of(p, 5, 19, 105) is None


def test_the_main_card_over_b_roll_shows_the_still_too():
    from rushes.stages.camoverlay import _held_runs, trim_sources
    from rushes.timeline import from_dicts

    p = from_dicts([{"src0": 1.0, "src1": 2.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30, "hold": [[0, 4], [20, 24]]}])[0]
    assert _held_runs(p, 0, 30) == [(0, 4, 4, True), (4, 4, 16, False), (20, 19, 4, True), (24, 24, 6, False)]
    assert _held_runs(p, 2, 22) == [(2, 4, 2, True), (4, 4, 16, False), (20, 19, 2, True)]
    card = [{"f0": 4, "frames": 4, "hold": True, "alpha_f0": 0}, {"f0": 4, "frames": 16, "alpha_f0": 4}]
    assert trim_sources(card, 2, 0)[0] == {"f0": 4, "frames": 2, "hold": True, "alpha_f0": 2}


def test_shown_reads_each_item_once_and_closes_its_source():
    read, closed = [], []

    def source():
        try:
            for i in range(10):
                read.append(i)
                yield i
        finally:
            closed.append(True)

    order = holds.donors(8, [[0, 2], [5, 7]])
    assert order == [2, 2, 2, 3, 4, 4, 4, 7]
    assert list(holds.shown(source(), order)) == order
    assert read == list(range(8)) and closed
