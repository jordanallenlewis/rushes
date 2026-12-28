"""Thumbnail frame picking and the direct creative-to-compositor stage."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.matte import MATTE
from rushes.engines.matte import fake_engine as fake_matte

from .conftest import atomic_ffmpeg, has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H = 1280, 720


@pytest.fixture(scope="module", autouse=True)
def _reuse_inputs(session_clip, tmp_path_factory):
    """Reuse only synthetic clips and their decoded PNGs. Selection, hashing and drawing run on private copies."""
    import hashlib

    from rushes import hardware
    from rushes.stages import thumbnails

    probe = tmp_path_factory.mktemp("encoders") / "probe.json"
    grab = thumbnails._grab
    frames = {}

    def frame(src, at, dst, exposure="", work_height=0):
        key = hashlib.sha256(Path(src).read_bytes()).digest(), at, json.dumps(exposure, sort_keys=True), work_height
        if key not in frames:
            grab(src, at, dst, exposure, work_height)
            frames[key] = dst.read_bytes()
        else:
            dst.write_bytes(frames[key])
        return dst

    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(globals(), "atomic_ffmpeg", session_clip)
        mp.setattr(hardware, "encoder_probe_file", lambda: probe)
        mp.setattr(thumbnails, "_grab", frame)
        yield


def _analysis(rows: list[dict], offset: float = 0.0) -> dict:
    return {"fps": 2.0, "rushes": {"main": {"offset": offset, "faces": rows, "activity": rows}}}


def _row(t: float, yaw: float | None, pitch: float | None, box=(0.4, 0.2, 0.2, 0.36)) -> dict:  # noqa: ANN001
    return {"t": t, "value": 0.0, "box": box, "yaw": yaw, "pitch": pitch, "frontal": yaw is not None, "n": 1}


def test_whole_head_filter_requires_hair_headroom_and_side_margins():
    from rushes.thumbs.pick import whole_head_filter, whole_head_visible

    safe = _row(1.0, 0.0, 0.0, box=(0.2, 0.25, 0.3, 0.3))
    hair_cut = _row(2.0, 0.0, 0.0, box=(0.2, 0.08, 0.3, 0.3))
    jaw_at_left = _row(3.0, 0.0, 0.0, box=(0.019, 0.25, 0.3, 0.3))
    jaw_at_right = _row(4.0, 0.0, 0.0, box=(0.701, 0.25, 0.28, 0.3))
    assert whole_head_visible(safe)
    assert not any(whole_head_visible(row) for row in (hair_cut, jaw_at_left, jaw_at_right))
    assert whole_head_filter([hair_cut, safe, jaw_at_left, jaw_at_right]) == [safe]


def test_whole_head_filter_accepts_nasa_cached_feature_rows_when_geometry_passes():
    from rushes.thumbs.pick import whole_head_filter

    assets = os.environ.get("RUSHES_THUMB_ASSETS")
    cache = Path(assets).parents[1] / "pickfeat" / "nasa.json" if assets else None
    if cache is None or not cache.is_file():
        pytest.skip("NASA picker feature cache is not installed")
    features = json.loads(cache.read_text())["rows"]
    rows = [
        {
            **row,
            "box": (0.2, 0.25, 0.3, 0.3) if index % 2 else (0.2, 0.07, 0.3, 0.3),
        }
        for index, row in enumerate(features)
    ]
    passed = whole_head_filter(rows)
    expected_times = {row["t"] for index, row in enumerate(features) if index % 2}
    assert passed and len(passed) == len(rows) // 2
    assert {row["t"] for row in passed} == expected_times


def test_whole_head_filter_accepts_public_nasa_face_track_and_smile_frame():
    from rushes.thumbs.pick import whole_head_filter

    assets = os.environ.get("RUSHES_THUMB_ASSETS")
    analysis = Path(assets).parents[1] / "nasarun" / "run" / "work" / "analysis.json" if assets else None
    if analysis is None or not analysis.is_file():
        pytest.skip("NASA public face track is not installed")
    rows = [row for row in json.loads(analysis.read_text())["rushes"]["main"]["faces"] if row.get("box")]
    passed = whole_head_filter(rows)
    assert len(rows) == 316
    assert len(passed) == 316
    assert any(float(row["t"]) == pytest.approx(23.4) for row in passed)


def test_public_nasa_cached_features_rank_smile_over_mid_speech_and_hands():
    from rushes.thumbs.pick import rank_cached_features

    cache = json.loads((Path(__file__).parent / "data" / "nasa_picker_features.json").read_text())
    ranked = rank_cached_features(cache["rows"])
    positions = {row.get("label"): index for index, row in enumerate(ranked)}
    assert positions["good"] < 3
    assert positions["good"] < positions["bad_mouth"]
    assert positions["good"] < positions["bad_hand"]


def _three_scenes(path: Path) -> None:
    """Three scenes that look different, so that three frames are chosen."""
    scenes = [
        "testsrc2=size=960x540:rate=10:duration=4",
        "mandelbrot=size=960x540:rate=10",
        "smptebars=size=960x540:rate=10:duration=4",
    ]
    inputs = [part for scene in scenes for part in ("-f", "lavfi", "-t", "4", "-i", scene)]
    joined = ["-filter_complex", "[0:v]setsar=1[a];[1:v]setsar=1[b];[2:v]setsar=1[c];[a][b][c]concat=n=3", "-pix_fmt", "yuv420p"]
    atomic_ffmpeg(path, *inputs, *joined)


def _stage_ctx(ctx_factory, tmp_path: Path, face: bool, *, runtime=12.0, size=(960, 540), **values):  # noqa: ANN001, ANN202
    from rushes.stages.cut import timeline

    defaults = {
        "thumbnails.count": 3,
        "thumbnails.width": W,
        "thumbnails.height": H,
        "thumbnails.creative.provider": "none",
        "generate.enabled": False,
        "matte.engine": "auto",
        "stages.skip": [],
    }
    ctx = ctx_factory(**{**defaults, **values})
    main = ctx.take / "take.mp4"
    width, height = size
    src = f"testsrc2=size={width}x{height}:rate=10:duration={runtime}"
    preset = ["-preset", "ultrafast"] if width >= 3840 else []
    atomic_ffmpeg(main, "-f", "lavfi", "-i", src, *preset, "-pix_fmt", "yuv420p")
    ingest = {
        "main": str(main),
        "cam": None,
        "audio_file": None,
        "duration": runtime,
        "width": width,
        "height": height,
        "fps": 10.0,
        "codec": "h264",
        "rotation": 0,
        "audio_streams": 0,
        "offsets": {},
        "warnings": [],
    }
    write_artifact(ctx.w("ingest.json"), "ingest", ingest)
    pieces = [{"src0": 0.0, "src1": runtime, "sids": []}]
    timeline(pieces, 10.0)
    edl = {
        "engine": "words",
        "fps": 10.0,
        "out_fps": 10.0,
        "source": str(main),
        "pieces": pieces,
        "runtime": runtime,
        "source_duration": runtime,
        "cut_sentences": [],
        "kept_sentences": [],
        "chapters": [],
        "reject": [],
        "warnings": [],
    }
    write_artifact(ctx.w("edl.json"), "edl", edl)
    box = [0.4, 0.15, 0.2, 0.4] if face else None
    faces = [
        {
            "t": index / 2,
            "box": box,
            "score": 0.9 if face else None,
            "yaw": 0.0 if face else None,
            "pitch": 0.0 if face else None,
            "frontal": face,
            "n": int(face),
        }
        for index in range(int(runtime * 2))
    ]
    faces = faces if face else []
    activity = [{"t": float(second), "value": 0.01} for second in range(int(runtime))]
    rush = {
        "rush": main.name,
        "offset": 0.0,
        "samples": int(runtime * 2),
        "size": [320, 180],
        "faces": faces,
        "scenes": [],
        "face_engine": "face/fake" if face else None,
        "face_reason": None if face else "no face engine",
        "activity": activity,
        "face_stats": {
            "samples": len(faces),
            "found": float(face),
            "present": float(face),
            "median_box": box,
            "jitter": 0.0,
        },
        "frontal": {"share": float(face), "of_faces": float(face), "yaw_max": 0.35, "pitch_max": 0.5},
    }
    write_artifact(ctx.w("analysis.json"), "analysis", {"fps": 2.0, "width": 320, "rushes": {"main": rush}})
    words = [
        {"w": word, "t0": index * 0.35, "t1": index * 0.35 + 0.25}
        for index, word in enumerate("A direct thumbnail uses distinct real frames and honest fallback layouts.".split())
    ]
    write_artifact(ctx.w("words.json"), "words", words)
    if not ctx.o("meta.json").exists():
        ctx.o("meta.json").parent.mkdir(parents=True, exist_ok=True)
        ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": "Video"}}))
    return ctx


def _small_ctx(ctx_factory, tmp_path, face, **values):
    # Keep the full-sized helper for the panel geometry check and the other modules that use it.
    return _stage_ctx(
        ctx_factory, tmp_path, face, size=(480, 270), runtime=8.0, **{"thumbnails.width": 640, "thumbnails.height": 360, **values}
    )


@ffmpeg_only
def test_direct_stage_writes_briefs_metrics_and_flagged_fallback(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages, run_stage

    engine = fake_matte("disc", id="matte/fake-direct")
    MATTE.register(engine)
    try:
        ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"matte.engine": "matte/fake-direct"})
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert cards
    for index, card in enumerate(cards, 1):
        assert Path(card["file"]).is_file()
        assert Path(card["brief"]).name == f"brief_{index}.json"
        assert card["creative"]["tier"] == "fallback"
        assert card["creative"]["attempts"] == []
        assert card["needs_a_look"] and any("creative tier" in reason for reason in card["needs_a_look_reasons"])
        assert {"skin_clipped_fraction", "text_clipped", "subject_bleeds_off_frame"} <= card["compositor"].keys()
        assert card["plates"][0]["id"] == "procedural"
        assert json.loads(Path(card["brief"]).read_text())["schema"] == "rushes.thumb-brief/1"


@ffmpeg_only
def test_direct_stage_degrades_without_face_or_matte(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages, run_stage

    ctx = _small_ctx(ctx_factory, tmp_path, face=True)
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert cards
    assert all(card["layout"] == "plain" and card["needs_a_look"] for card in cards)
    assert all(any("no face" in reason for reason in card["needs_a_look_reasons"]) for card in cards)


@ffmpeg_only
def test_stage_never_repeats_the_only_usable_frame(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage

    original = thumbnail_stage._distinct_frames

    def one_distinct(rows, rush, work, count, minimum, exposure="", work_height=0):  # noqa: ANN001, ANN202
        return original(rows, rush, work, 1, minimum, exposure, work_height)

    monkeypatch.setattr(thumbnail_stage, "_distinct_frames", one_distinct)
    ctx = _small_ctx(ctx_factory, tmp_path, face=True)
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 1
    assert any("only 1 distinct usable frame for 3" in notice for notice in cards[0]["notices"])
    assert not ctx.o("thumbnail_2.jpg").exists()


@ffmpeg_only
def test_main_screen_frames_offer_privacy_checked_panels(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage
    from rushes.thumbs import assemble as assembler
    from rushes.thumbs.assemble import PanelChoice
    from rushes.thumbs.creative import CreativeResult

    def fake_server(_cfg, _request):  # noqa: ANN001, ANN202
        return CreativeResult(
            {
                "schema": "rushes.thumb-creative/2",
                "plate_topic": "orbital landscape",
                "lines": [
                    {"text": "DIRECT", "emphasis": True, "color": "hot"},
                    {"text": "THUMBNAIL", "emphasis": False, "color": "white"},
                ],
                "claim": "direct thumbnail",
                "subject_side": "right",
                "mood": "cool",
            },
            "fake-server",
        )

    monkeypatch.setattr(thumbnail_stage, "choose_panel_crop", lambda _path: PanelChoice((0, 0, 960, 600), "safe UI crop"))
    monkeypatch.setattr(assembler, "choose_panel_crop", lambda _path: PanelChoice((0, 0, 960, 600), "safe UI crop"))
    monkeypatch.setattr(thumbnail_stage, "write_creative", fake_server)
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.count": 2})
    _three_scenes(ctx.take / "take.mp4")
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 2
    assert cards[0]["panels"]
    assert all(panel["id"].startswith("panel-") for panel in cards[0]["panels"])
    screen_plates = [plate for plate in cards[0]["plates"] if plate["kind"] == "screen"]
    assert screen_plates and all("panel crop" in plate["description"] for plate in screen_plates)
    brief = json.loads(Path(cards[0]["brief"]).read_text())
    assert "panel" in brief
    panel = brief["panel"]
    subject = brief["subject"]
    face = subject["grade"]["face"]
    panel_left, panel_right = panel["x"], panel["x"] + panel["width"] + 240
    face_left = subject["placement"][0] - face["rx"] * subject["scale"] * subject["squeeze"]
    face_right = subject["placement"][0] + face["rx"] * subject["scale"] * subject["squeeze"]
    assert panel_right < face_left or panel_left > face_right
    crop = next(Path(cards[0]["brief"]).parent.rglob("screen-*-panel-crop.png"))
    assert Image.open(crop).size == (960, 600)
    briefs = [json.loads(Path(card["brief"]).read_text()) for card in cards]
    assert briefs[0]["panel"]["file"] != briefs[1]["panel"]["file"]


@ffmpeg_only
def test_provider_receives_only_generic_topic_and_records_prompt(ctx_factory, tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from PIL import Image

    from rushes import util
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage
    from rushes.thumbs.creative import CreativeResult

    prompts = []

    def fake_generate(prompt, size, **kwargs):  # noqa: ANN001, ANN202
        if not isinstance(kwargs.get("ctx"), dict):
            prompts.append(prompt)
        path = tmp_path / "provider.png"
        Image.new("RGB", size, (20, 40, 80)).save(path)
        return SimpleNamespace(path=path, provider="fake", notices=[])

    def fake_creative(_cfg, _request):  # noqa: ANN001, ANN202
        return CreativeResult(
            {
                "schema": "rushes.thumb-creative/2",
                "plate_topic": "orbital control room",
                "lines": [
                    {"text": "DIRECT", "emphasis": True, "color": "hot"},
                    {"text": "THUMBNAIL", "emphasis": False, "color": "white"},
                ],
                "claim": "direct thumbnail",
                "subject_side": "right",
                "mood": "cool",
            },
            "test",
        )

    monkeypatch.setattr(util, "QUIET", False)
    monkeypatch.setattr(thumbnail_stage, "generate_image", fake_generate)
    monkeypatch.setattr(thumbnail_stage, "write_creative", fake_creative)
    ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.count": 1, "generate.enabled": True})
    assert run_stage(ctx, load_stages()["thumbnails"])
    assert prompts == ["orbital control room"]
    assert "thumbnails: plate prompt: orbital control room" in capsys.readouterr().err
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    provider = next(plate for plate in cards[0]["plates"] if plate["id"] == "provider")
    assert provider["prompt"] == "orbital control room"
    assert "provider.png" in json.loads(Path(cards[0]["brief"]).read_text())["plate"]["file"]
    assert cards[0]["generated"] is True  # its background was made (#1063)


def _picked(t: float, **values) -> dict:  # noqa: ANN003
    row = {
        "t": t,
        "eye_open": 1.0,
        "expression": {"mouth_open": False, "mar": 0.03, "smile": 0.6},
        "pucker": 0.0,
        "face_sharpness_rel": 1.0,
    }
    row.update(values)
    return row


def test_flattering_first_never_offers_an_unmeasured_or_mid_word_frame():
    from rushes.stages.thumbnails import flattering_first

    unmeasured = _picked(16.0, eye_open=None, expression={"mar": None, "mouth_open": None})
    mid_word = _picked(20.0, expression={"mouth_open": True, "mar": 0.3})
    good = [_picked(23.3), _picked(60.8)]
    assert flattering_first([unmeasured, good[0], mid_word, good[1]]) == good
    # with no measured face at all, the picker's order stays (and the stage flags every card)
    assert flattering_first([unmeasured, mid_word]) == [unmeasured, mid_word]


@ffmpeg_only
def test_measured_expressions_of_a_static_camera_count_as_distinct(tmp_path):
    from rushes.stages.thumbnails import _distinct_frames

    still = tmp_path / "still.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:size=320x180:rate=10:duration=8"]
        + ["-pix_fmt", "yuv420p", still],
        check=True,
    )
    rows = [_picked(t, expression_distinct=True) for t in (1.0, 3.5, 6.0)]
    picked = _distinct_frames(rows, still, tmp_path, 3, 10)
    assert [row["t"] for row in picked] == [1.0, 3.5, 6.0]  # one locked-off shot, three measured-apart expressions
    unmeasured = [{"t": 1.0}, {"t": 3.5}]
    assert len(_distinct_frames(unmeasured, still, tmp_path, 3, 10)) == 1  # unmeasured frames still need a new picture


def _same_picture(monkeypatch):  # noqa: ANN001, ANN202
    from rushes.stages import thumbnails as thumbnail_stage

    def grab(_src, _at, dst, _exposure="", _work_height=0):  # noqa: ANN001, ANN202
        Image.new("RGB", (64, 36), (128, 128, 128)).save(dst)
        return dst

    monkeypatch.setattr(thumbnail_stage, "_grab", grab)


def test_measured_but_identical_expressions_still_need_a_new_picture(tmp_path, monkeypatch):
    """Review F1: a measured face alone does not prove a different expression (the picker's fill pass keeps frames
    apart only in time), so three identical expressions of one locked-off shot are one candidate, not three."""
    from rushes.stages.thumbnails import _distinct_frames

    _same_picture(monkeypatch)
    same = {"mouth_open": False, "mar": 0.03, "smile": 0.0, "embedding": [0.1, 0.2]}
    rows = [_picked(t, expression=dict(same)) for t in (1.0, 3.5, 6.0)]
    assert [row["t"] for row in _distinct_frames(rows, tmp_path / "x.mp4", tmp_path, 3, 10)] == [1.0]
    # the picker's fill-pass frames carry expression_distinct=False: still one picture
    filled = [_picked(t, expression=dict(same), expression_distinct=t == 1.0) for t in (1.0, 3.5, 6.0)]
    assert len(_distinct_frames(filled, tmp_path / "x.mp4", tmp_path, 3, 10)) == 1
    # expression records measured apart count as distinct even when the whole-frame hash is the same
    apart = [_picked(t, expression={**same, "embedding": [e, 0.2]}) for t, e in ((1.0, 0.1), (3.5, 0.5), (6.0, 0.9))]
    assert [row["t"] for row in _distinct_frames(apart, tmp_path / "x.mp4", tmp_path, 3, 10)] == [1.0, 3.5, 6.0]


def test_edge_halo_fails_its_gate_at_the_profile_limit():
    """Review F2: the measured cut-out halo is enforced, not only reported."""
    from rushes.stages.thumbnails import MAX_EDGE_HALO, _gate_results

    metrics = {
        "min_text_height_px_at_320": 40.0,
        "skin_clipped_fraction": 0.0,
        "text_clipped": False,
        "subject_straight_vertical_edge_px": 0,
        "subject_bleeds_off_frame": False,
    }
    row = _picked(1.0)
    clean = _gate_results({**metrics, "edge_halo": MAX_EDGE_HALO}, row, True, False, None, 10, 720)
    assert clean["edge_halo"] and all(clean.values())
    halo = _gate_results({**metrics, "edge_halo": MAX_EDGE_HALO + 1}, row, True, False, None, 10, 720)
    assert halo["edge_halo"] is False
    assert _gate_results({**metrics, "edge_halo": 5.0}, row, True, False, None, 10, 720, max_edge_halo=6.0)["edge_halo"]


@ffmpeg_only
def test_thumbnails_stage_fails_a_card_with_an_edge_halo(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage

    original = thumbnail_stage.render_brief

    def haloed(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        rendered = original(*args, **kwargs)
        rendered.metrics["edge_halo"] = 12.0
        return rendered

    monkeypatch.setattr(thumbnail_stage, "render_brief", haloed)
    ctx = _small_ctx(ctx_factory, tmp_path, face=True)
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert cards and all(card["gates"]["edge_halo"] is False and card["pass"] is False for card in cards)
    assert all(any("halo" in reason for reason in card["needs_a_look_reasons"]) for card in cards)


# Public NASA take, measured by the face landmarker: (mouthSmile, MAR, jawOpen).
NASA_GRIN_23 = (0.7832, 0.3014, 0.0595)  # a real grin, eyes and cheeks smiling
NASA_GRIN_26 = (0.7394, 0.3370, 0.0671)
NASA_MID_WORD_60 = (0.507, 0.2623, 0.1173)  # issue #265: wide-open mouth mid-word, scored as a smile before
NASA_MID_WORD_60_RESAMPLED = (0.5345, 0.2547, 0.1331)
NASA_MID_WORD_45 = (0.5630, 0.2180, 0.0484)  # lips parted, jaw up, only a hint of a smile


@pytest.mark.parametrize("values", [NASA_GRIN_23, NASA_GRIN_26])
def test_a_real_grin_with_teeth_counts_as_a_smile(values):
    from rushes.thumbs.pick import real_smile

    assert real_smile(*values)


@pytest.mark.parametrize("values", [NASA_MID_WORD_60, NASA_MID_WORD_60_RESAMPLED, NASA_MID_WORD_45])
def test_a_mid_word_open_mouth_with_a_slight_smile_is_not_a_grin(values):
    from rushes.thumbs.pick import expression_score, frame_flattering, real_smile

    smile, mar, jaw = values
    assert not real_smile(smile, mar, jaw)
    scored = expression_score({"ear": 0.3, "mar": mar, "smile": smile, "jaw_open": jaw}, (0.3, 0.02), (0.1, 0.05))
    assert not scored["pass"] and scored["reason"] == "open_mouth"
    record = {"t": 60.8, "eye_open": 1.0, "face_sharpness_rel": 1.0, "pucker": 0.0, "expression": scored}
    assert not frame_flattering(record)[0]


def test_a_closed_mouth_smile_still_passes():
    from rushes.thumbs.pick import real_smile

    assert real_smile(0.55, 0.15, 0.11)  # lips barely apart: the spread-mouth rule, not the grin rule


def test_cards_say_when_the_take_has_no_engaged_expression():
    from rushes.stages.thumbnails import expression_note

    neutral = {"score": {"expression": {"expression": "neutral"}}}
    smiling = {"score": {"expression": {"expression": "smile"}}}
    assert "no engaged expression" in (expression_note([neutral, neutral]) or "")
    assert expression_note([neutral, smiling]) is None
    assert expression_note([{"score": {}}]) is None  # no face measured: the unflattering-frame flag covers it


# ---- staged scenes: the default when a local scene generator and a concept model are there (fakes for both)

_CONCEPTS = [
    {
        "idea": "the honest fallback is a polar bear relaxing in front of a fan",
        "claim": "honest fallback layouts",
        "layout": "scene",
        "scene": "a big blue ball on a plain hot orange background",
        "before": "",
        "person": "left",
        "words": "fallback stays honest",
    },
    {
        "idea": "raw frames become finished thumbnails",
        "claim": "distinct real frames",
        "layout": "before_after",
        "scene": "a finished glossy blue vase on a plain orange background",
        "before": "a rough grey clay vase on a plain orange background",
        "person": "none",
        "words": "frames stay real",
    },
]

_CONCEPTS.append({**_CONCEPTS[0], "scene": "a clock on a bright red wall", "words": "layouts stay distinct"})


class _FixedScene:
    """A fake scene generator: a fixed picture (an orange field, lit from the left, with a blue ball on the right)."""

    def __new__(cls):  # noqa: ANN204
        from rushes.generate.providers import Capability, Generated, Limits, Provider, ProviderKind

        class Fixed(Provider):
            name = "fixed-scene"
            kind = ProviderKind.LOCAL
            capabilities = frozenset({Capability.IMAGE})
            limits = Limits()
            quality_rank = 10_000
            prompts: list[str] = []

            def available(self, settings=None) -> bool:  # noqa: ANN001
                return True

            def generate(self, request):  # noqa: ANN001, ANN202
                from PIL import ImageDraw

                type(self).prompts.append(request.prompt)
                width, height = request.size
                image = Image.new("RGB", request.size, (255, 120, 0))
                ImageDraw.Draw(image).ellipse((width * 0.55, height * 0.15, width * 0.95, height * 0.9), fill=(30, 90, 200))
                request.output.parent.mkdir(parents=True, exist_ok=True)
                image.save(request.output)
                return Generated(request.output, model="fixed", version="3.0")

        return Fixed()


def _staged_run(ctx_factory, tmp_path, monkeypatch, concepts, faces=None, text=None, **values):  # noqa: ANN001, ANN202
    from rushes.generate import providers
    from rushes.llm import TierAnswer
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage
    from rushes.thumbs import concept as concept_module

    fixed = _FixedScene()
    providers.register(fixed, replace=True)
    engine = fake_matte("disc", id="matte/fake-staged")
    MATTE.register(engine)
    seen = []

    def fake_tier(cfg, system, user, schema, check, **kwargs):
        seen.append(user)
        if not concepts:
            return TierAnswer(None, None, "no model tier answered")
        reply = {"schema": concept_module.SCHEMA_ID, "concepts": concepts}
        assert not check(reply)
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(concept_module, "ask_tiers", fake_tier)
    monkeypatch.setattr(thumbnail_stage, "write_creative", lambda *args: thumbnail_stage.CreativeResult(None, "fallback"))
    values["thumbnails.creative.provider"] = "auto"
    monkeypatch.setattr(thumbnail_stage, "detect_faces", faces or (lambda image: []))
    try:
        ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"matte.engine": "matte/fake-staged", **values})
        said = "Fallback stays honest. Frames stay real. Layouts stay distinct.".split()  # the words of `_CONCEPTS`
        spoken = [
            *read_artifact(ctx.w("words.json"), "words"),
            *({"w": w, "t0": 5 + i / 3, "t1": 5.2 + i / 3} for i, w in enumerate(said)),
        ]
        write_artifact(ctx.w("words.json"), "words", spoken)
        if text is not None:
            write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"text": text}})
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
        providers.unregister(fixed.id)
    return read_artifact(ctx.o("thumbnails.json"), "thumbnails"), type(fixed).prompts, seen, ctx


@ffmpeg_only
def test_staged_scenes_are_the_default_when_a_scene_generator_runs(ctx_factory, tmp_path, monkeypatch):
    cards, prompts, requests, ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS)
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    assert doc["staged"]["used"] and "local:fixed-scene" in doc["staged"]["reason"]
    assert [card["layout"] for card in cards] == ["scene", "before_after", "scene"]
    assert all(card["generated"] for card in cards)
    assert "distinct real frames" in requests[0]  # the concept step reads the whole video
    scene, pair = cards[0], cards[1]
    assert scene["staged"]["side"] in ("left", "right") and scene["cutout"] is not None  # the real cut-out
    assert scene["staged"]["scenes"]["scene"]["provider"] == "local:fixed-scene"
    assert scene["staged"]["scenes"]["scene"]["version"] == "3.0"
    assert scene["staged"]["scenes"]["scene"]["prompt"].endswith("no text, no people")
    assert set(pair["staged"]["scenes"]) == {"before", "scene"} and pair["cutout"] is None
    assert all(prompt.endswith("no text, no people") for prompt in prompts)
    assert all("Safety and composition" in prompt for prompt in prompts)  # generate's no-real-person clause
    for card in cards:
        assert Path(card["file"]).is_file()
        assert {"text_readable_at_320", "face_not_covered", "face_not_burnt_out", "no_cutout_halo", "words_within_limit"} <= set(
            card["gates"]
        )
        assert card["score"]["study"]["scheme"] == "rushes.thumb-study/1"
    assert sorted(card["score"]["rank"] for card in cards) == [1, 2, 3]


@ffmpeg_only
def test_no_concept_keeps_the_frame_and_plate_recipe_and_says_so(ctx_factory, tmp_path, monkeypatch):
    cards, prompts, _requests, ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, [])
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    assert doc["staged"] == {"used": False, "reason": "no concept: no model tier answered"}
    assert not any(card["generated"] for card in cards)  # real frames on a drawn background
    assert prompts == [] and all(card["layout"] in ("subject", "plain") for card in cards)


@ffmpeg_only
def test_a_generated_scene_with_a_face_is_never_used(ctx_factory, tmp_path, monkeypatch):
    cards, prompts, _requests, ctx = _staged_run(
        ctx_factory, tmp_path, monkeypatch, _CONCEPTS[:1], faces=lambda image: [[0.4, 0.2, 0.2, 0.3, 0.9]]
    )
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    assert not doc["staged"]["used"] and "shows a face" in doc["staged"]["reason"]
    assert len(prompts) == 2  # two seeds tried, then the recipe
    assert all(card["layout"] in ("subject", "plain") for card in cards)


@ffmpeg_only
def test_a_generated_scene_nothing_can_check_for_faces_is_never_used(ctx_factory, tmp_path, monkeypatch):
    cards, prompts, _requests, ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS, faces=lambda image: None)
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    assert not doc["staged"]["used"] and "no face detector" in doc["staged"]["reason"]
    assert len(prompts) == 1  # the next scene could not be checked either
    assert all(card["layout"] in ("subject", "plain") for card in cards)


@ffmpeg_only
def test_staged_scenes_off_with_provider_plate_false(ctx_factory, tmp_path, monkeypatch):
    cards, prompts, _requests, ctx = _staged_run(
        ctx_factory, tmp_path, monkeypatch, _CONCEPTS, **{"thumbnails.provider_plate": False}
    )
    assert json.loads(ctx.o("thumbnails.json").read_text())["staged"]["reason"] == "thumbnails.provider_plate is false"
    assert prompts == []


def test_temperature_plate_follows_words_and_measured_colour(tmp_path):
    from rushes.stages.thumbnails import _temperature_plate

    plates = {}
    for key, colour in [("a", "orange"), ("b", "gray"), ("c", "deepskyblue")]:
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (120, 60), colour).save(path)
        plates[key] = {"path": path}
    cold = [{"text": "ICE AGE"}, {"text": "COLDER"}]
    assert _temperature_plate(plates, "a", cold) == "c"
    assert _temperature_plate(plates, "c", [{"text": "WARMED"}]) == "a"
    assert _temperature_plate(plates, "a", [{"text": "FASTER"}]) == "a"
    assert _temperature_plate(plates, "c", [{"text": "HOT AND COLD"}]) == "c"
    del plates["c"]
    assert _temperature_plate(plates, "a", cold) == "b"
    del plates["b"]
    assert _temperature_plate(plates, "a", cold) == "a"


@ffmpeg_only
@pytest.mark.parametrize("limited", [False, True])
def test_missing_scenes_use_real_recipe_and_rank_together(ctx_factory, tmp_path, monkeypatch, limited):
    concepts = _CONCEPTS if limited else _CONCEPTS[:1]
    cards, prompts, asks, _ = _staged_run(
        ctx_factory, tmp_path, monkeypatch, concepts, **{"generate.max_per_run": 1 if limited else 0}
    )
    assert len(asks) == (1 if limited else 3)
    assert len(prompts) == 1
    assert cards[0]["staged"]["concept"] == concepts[0]
    assert len({card["text"].lower() for card in cards}) == len(cards) == 2  # one scene and the take's one real frame
    assert sorted(card["score"]["rank"] for card in cards) == [1, 2]
    for card in cards[1:]:
        assert "frame-and-plate" in card["notices"][-1]
        assert ("max_per_run" if limited else "distinct concepts") in card["notices"][-1]
        assert "duplicate_distance" in card["gate_results"] and Path(card["file"]).exists()
    assert all(len(card["creative"]["attempts"]) == len(asks) for card in cards)


@ffmpeg_only
def test_plate_failure_recomposes_without_more_generation(ctx_factory, tmp_path, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ValueError("plate unavailable")

    monkeypatch.setattr("rushes.stages.thumbnails._offered_assets", unavailable)
    cards, prompts, _, _ = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS[:1])
    assert len(cards) == 2 and len(prompts) == 1
    for card in cards[1:]:
        assert "repeated the best" in card["notices"][0]
        assert "plate unavailable" in card["notices"][0]
        assert card["staged"]["scenes"] == cards[0]["staged"]["scenes"]
        assert card["source_t"] != cards[0]["source_t"] or "no different presenter frame available" in card["notices"]


def test_presenter_exclusive_end():
    from rushes.thumbs.pick import presenter_faces

    track = [{"t": 2.0, "box": [0.1, 0.2, 0.3, 0.4]}]
    assert presenter_faces({"faces": track}, [(1, 2)]) == []
    assert presenter_faces({"faces": track}, [(2, 3)]) == track


def test_scene_availability_changes_thumbnail_key(ctx_factory, monkeypatch):
    from rushes.pipeline import cache_key, load_stages
    from rushes.stages import thumbnails

    ctx = ctx_factory(**{"thumbnails.count": 1})
    stage = load_stages()["thumbnails"]
    monkeypatch.setattr(thumbnails, "image_ready", lambda *a, **kw: (None, []))
    before = cache_key(ctx, stage)
    monkeypatch.setattr(thumbnails, "image_ready", lambda *a, **kw: ("local:fixed", []))
    assert cache_key(ctx, stage) != before


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "band", "poster"])
def test_only_cleared_headline_sources(ctx_factory, tmp_path, monkeypatch, style):
    from rushes.stages import thumbnails
    from rushes.thumbs.concept import ConceptResult

    ctx = _small_ctx(
        ctx_factory, tmp_path, face=True, **{"thumbnails.count": 1, "thumbnails.style": style, "scan.words": ["private phrase"]}
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][0]["src0"] = 0.3
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ctx.w("scan.json").write_text(
        json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[0.5, 0.8, "scan"], [1.1, 1.2, "redact"]]})
    )
    seen = []

    def concepts(cfg, request):
        seen.append(request.transcript_excerpt)
        return ConceptResult([], "fallback")

    def propose(cfg, request):
        seen.append(request.transcript_excerpt)
        return thumbnails.CreativeResult({"lines": [{"text": "private phrase"}]}, "local")

    monkeypatch.setattr(thumbnails, "image_ready", lambda *a, **kw: ("local:fixed", []))
    monkeypatch.setattr(thumbnails, "write_concepts", concepts)
    monkeypatch.setattr(thumbnails, "write_creative", propose)
    thumbnails.thumbnails(ctx)
    assert seen == [""] * (2 if style == "face" else 1)
    assert "private phrase" not in read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]["text"].lower()


@ffmpeg_only
def test_staged_headline_is_rechecked_after_selection(ctx_factory, tmp_path, monkeypatch):
    cards, _, _, _ = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS, **{"scan.words": ["^fallback stays honest$"]})
    assert any(card["layout"] == "scene" and not card["text"] for card in cards)
    assert all(card["text"].lower() != "fallback stays honest" for card in cards)


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "band", "poster"])
def test_edited_headline(ctx_factory, tmp_path, style):
    from rushes.pipeline import cache_key, load_stages
    from rushes.stages import thumbnails

    ctx = _small_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.count": 1, "thumbnails.style": style})
    stage = load_stages()["thumbnails"]
    edits = ctx.take / "edits.json"
    write_artifact(edits, "edits", {"thumbnail": {"text": "OLD TITLE"}})
    before = cache_key(ctx, stage)
    write_artifact(edits, "edits", {"thumbnail": {"text": "BRIGHT SKIES"}})
    assert cache_key(ctx, stage) != before
    thumbnails.thumbnails(ctx)
    assert read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]["text"] == "BRIGHT SKIES"


@ffmpeg_only
@pytest.mark.parametrize("face", [True, False])
@pytest.mark.parametrize("count", [1, 3])
def test_a_fixed_headline_needs_no_title_and_no_words_on_screen(ctx_factory, tmp_path, count, face):
    """#1209: the face style looked for a stand-in line in an empty list and stopped, with the headline given."""
    from rushes.stages import thumbnails

    ctx = _small_ctx(ctx_factory, tmp_path, face=face, **{"thumbnails.count": count, "thumbnails.style": "face"})
    ctx.o("meta.json").unlink(missing_ok=True)
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"text": "BRIGHT SKIES"}})
    assert thumbnails._title(ctx) == ""  # noqa: SLF001
    thumbnails.thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    # with the same words on each, one that would look like another is left out
    assert 1 <= len(cards) <= count and {card["text"] for card in cards} == {"BRIGHT SKIES"}
    assert all(Path(card["file"]).stat().st_size for card in cards)


@ffmpeg_only
def test_edited_headline_overrides_scene_concepts(ctx_factory, tmp_path, monkeypatch):
    cards, _, _, _ = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS, text="BRIGHT SKIES")
    assert {card["text"] for card in cards} == {"BRIGHT SKIES"}


@ffmpeg_only
def test_words_and_backgrounds_are_made_ahead_and_stay_the_same(ctx_factory, tmp_path, monkeypatch):
    """Each thumbnail waited for its text and its background in turn (308 s of a run): the next text is written
    while a background is drawn, from exactly the request it had before."""
    import threading
    from types import SimpleNamespace

    from PIL import Image

    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage
    from rushes.thumbs.creative import CreativeResult

    asked, next_text, waited = [], threading.Event(), []
    texts = [("DIRECT", "THUMBNAIL"), ("THUMBNAIL", "DIRECT")]

    def creative(_cfg, request):  # noqa: ANN001, ANN202
        n = len(request.earlier_candidates)
        asked.append([dict(item) for item in request.earlier_candidates])
        if n == 1:
            next_text.set()
        lines = [{"text": text, "emphasis": i == 0, "color": "white"} for i, text in enumerate(texts[n])]
        brief = {"plate_topic": f"orbital room {n}", "lines": lines, "claim": "direct thumbnail"}
        return CreativeResult({"schema": "rushes.thumb-creative/2", "subject_side": "right", "mood": "cool", **brief}, "test")

    def draw(prompt, size, **kwargs):  # noqa: ANN001, ANN003, ANN202
        if not isinstance(kwargs.get("ctx"), dict):  # not the plain background
            waited.append(next_text.wait(60))  # the first is still drawn when the second text is asked for
        path = tmp_path / f"drawn-{uuid.uuid4().hex}.png"
        Image.new("RGB", size, (20, 40, 80)).save(path)
        return SimpleNamespace(path=path, provider="fake", notices=[])

    monkeypatch.setattr(thumbnail_stage, "generate_image", draw)
    monkeypatch.setattr(thumbnail_stage, "write_creative", creative)
    keys = {"thumbnails.count": 2, "generate.enabled": True, "thumbnails.creative.provider": "auto"}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.width": 640, "thumbnails.height": 360, **keys})
    _three_scenes(ctx.take / "take.mp4")
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert waited == [True] * 2 and not [t for t in threading.enumerate() if t.name == "rushes-thumbs-ahead"]
    assert [len(earlier) for earlier in asked] == [0, 1]
    assert [[item["headline"] for item in earlier] for earlier in asked] == [[], ["DIRECT THUMBNAIL"]]
    assert [card["text"] for card in cards] == [" ".join(words) for words in texts]
    drawn = [next(plate["prompt"] for plate in card["plates"] if plate["id"] == "provider") for card in cards]
    assert drawn == ["orbital room 0", "orbital room 1"]


def _ahead_run(ctx_factory, tmp_path, monkeypatch, creative, count=3):  # noqa: ANN001, ANN202
    """A run of ``count`` thumbnails with ``creative`` for the words; returns how to start it and the pictures drawn."""
    from types import SimpleNamespace

    from PIL import Image

    from rushes.stages import thumbnails as thumbnail_stage

    drawn = []

    def draw(prompt, size, **kwargs):  # noqa: ANN001, ANN003, ANN202
        if not isinstance(kwargs.get("ctx"), dict):  # not the plain background
            drawn.append(prompt)
        path = tmp_path / f"drawn-{uuid.uuid4().hex}.png"  # two at once never share a file, as with the real maker
        Image.new("RGB", size, (20, 40, 80)).save(path)
        return SimpleNamespace(path=path, provider="fake", notices=[])

    monkeypatch.setattr(thumbnail_stage, "generate_image", draw)
    monkeypatch.setattr(thumbnail_stage, "write_creative", creative)
    keys = {"thumbnails.count": count, "generate.enabled": True, "thumbnails.creative.provider": "auto"}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.width": 640, "thumbnails.height": 360, **keys})
    _three_scenes(ctx.take / "take.mp4")
    return ctx, drawn


def _words(n, text):  # noqa: ANN001, ANN202
    from rushes.thumbs.creative import CreativeResult

    lines = [{"text": text, "emphasis": True, "color": "white"}]
    brief = {"plate_topic": f"orbital room {n}", "lines": lines, "claim": "direct thumbnail"}
    return CreativeResult({"schema": "rushes.thumb-creative/2", "subject_side": "right", "mood": "cool", **brief}, "test")


@ffmpeg_only
def test_a_failure_ahead_is_told_as_it_was(ctx_factory, tmp_path, monkeypatch):
    """Words that fail for a later thumbnail must not cancel the picture of an earlier one: the run would end with
    "cancelled" and not with the reason."""
    import threading

    from rushes.contract import RushesError
    from rushes.pipeline import load_stages
    from rushes.stages import thumbnails as thumbnail_stage

    failed = threading.Event()

    def creative(_cfg, request):  # noqa: ANN001, ANN202
        earlier = len(request.earlier_candidates)
        if earlier == 2:
            failed.set()
            raise RushesError("stage_failed", "the model is out of words")
        return _words(earlier, ["DIRECT", "THUMBNAIL"][earlier])

    ctx, drawn = _ahead_run(ctx_factory, tmp_path, monkeypatch, creative)
    first = thumbnail_stage._provider_plate

    def slow(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        assert failed.wait(60)  # the pictures of the first two are made after the third text has failed
        return first(*args, **kwargs)

    monkeypatch.setattr(thumbnail_stage, "_provider_plate", slow)
    with pytest.raises(RushesError, match="out of words"):
        load_stages()["thumbnails"].fn(ctx)
    assert drawn == ["orbital room 0", "orbital room 1"]
    assert not [t for t in threading.enumerate() if t.name == "rushes-thumbs-ahead"]


@ffmpeg_only
def test_nothing_more_is_drawn_ahead_for_words_that_were_dropped(ctx_factory, tmp_path, monkeypatch):
    """A first thumbnail that falls back to the title changes every later request: what was made ahead does not fit any
    more. No further (perhaps paid) picture is drawn for the old words, and never two at once."""
    import threading
    import time

    from rushes.pipeline import load_stages
    from rushes.stages import thumbnails as thumbnail_stage

    busy, most, scored, drawn = [], [], threading.Event(), []
    texts = ["DIRECT", "THUMBNAIL", "DIRECT THUMBNAIL"]

    def creative(_cfg, request):  # noqa: ANN001, ANN202
        earlier = [item["headline"] for item in request.earlier_candidates]
        return _words(f"{len(earlier)} after {earlier[:1]}", texts[len(earlier)])

    ctx, _ = _ahead_run(ctx_factory, tmp_path, monkeypatch, creative)
    plate, assemble, score = thumbnail_stage._provider_plate, thumbnail_stage.assemble, thumbnail_stage.score_candidate

    def draw(ctx_, topic, *rest):  # noqa: ANN001, ANN002, ANN202
        busy.append(1)
        most.append(len(busy))
        drawn.append(topic)
        try:
            if topic == "orbital room 1 after ['DIRECT']":  # still being drawn when the first thumbnail is done
                assert scored.wait(60)
                time.sleep(2)
            return plate(ctx_, topic, *rest)
        finally:
            busy.pop()

    def first_fails(brief, inputs):  # noqa: ANN001, ANN202
        if not scored.is_set():
            raise ValueError("no room for the words")
        return assemble(brief, inputs)

    def score_and_tell(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        result = score(*args, **kwargs)
        scored.set()
        return result

    monkeypatch.setattr(thumbnail_stage, "_provider_plate", draw)
    monkeypatch.setattr(thumbnail_stage, "assemble", first_fails)
    monkeypatch.setattr(thumbnail_stage, "score_candidate", score_and_tell)
    load_stages()["thumbnails"].fn(ctx)
    title = read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]["text"]
    assert title != "DIRECT"
    old, new = "['DIRECT']", f"[{title!r}]"
    assert drawn == ["orbital room 0 after []", f"orbital room 1 after {old}"] + [f"orbital room {n} after {new}" for n in (1, 2)]
    assert max(most) == 1
    assert not [t for t in threading.enumerate() if t.name == "rushes-thumbs-ahead"]
