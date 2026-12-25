"""The moves stage: work/moves.json, agent-mind events, profile defaults, keys with moves off."""

import io
import json
import subprocess

import pytest
from PIL import ImageDraw

from rushes.artifacts import read_artifact, write_artifact
from rushes.events import Events, check_sequence
from rushes.pipeline import Ctx, cache_key, load_stages, run_stage
from rushes.profiles import load

from .conftest import has_ffmpeg
from .test_moves import face_track, make_pieces, salience_for, sentences_for, words_for
from .test_screen_reframe import fake_desktop


def _run_folder(tmp_path, overrides=(), profile="talking-head", src=(1920, 1080)):
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    # 3 s pieces: no style gap in the fixture; the flow is off here (its own test turns it on) so moments drive the moves
    # min_cut_step = 0: these tests check ids, vetoes and events on the small hard punches (their own test turns it on)
    over = ["render.width=1920", "render.height=1080", "moves.min_gap_s=1", "moves.flow=false", "moves.min_cut_step=0"]
    prof = load(profile, hardware="cpu", overrides=[*over, *overrides])
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    pieces = make_pieces([12.0, 3.0, 3.0, 4.0, 3.0])
    ing = {"main": str(take / "main.mp4"), "duration": 40.0, "fps": 30.0, "offsets": {}, "width": src[0], "height": src[1]}
    ing |= {"codec": "h264", "rotation": 0, "audio_streams": 1, "audio_file": None, "warnings": []}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": ing["main"], "pieces": pieces}
    edl |= {"runtime": pieces[-1]["out1"], "chapters": [], "cut_sentences": [], "kept_sentences": list(range(5))}
    edl |= {"source_duration": 40.0, "reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    faces = face_track(pieces)
    rush = {"rush": "main.mp4", "offset": 0.0, "samples": len(faces), "face_engine": "face/fake", "face_reason": None}
    rush |= {"faces": faces, "activity": [], "scenes": []}
    rush["face_stats"] = {"samples": len(faces), "found": 1.0, "present": 1.0, "median_box": faces[0]["box"]}
    rush["frontal"] = {"share": 1.0, "of_faces": 1.0, "yaw_max": 0.35, "pitch_max": 0.5}
    an = {"fps": 2.0, "width": 480, "rushes": {"main": rush}}
    write_artifact(ctx.w("analysis.json"), "analysis", an)
    write_artifact(ctx.w("words.json"), "words", words_for(pieces, first={1: "never"}))
    sents = sentences_for(pieces)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    sal = salience_for(pieces, [0.9] * len(pieces))
    write_artifact(ctx.w("salience.json"), "salience", {"source": "rules", "why": "test", "dropped": [], "sentences": sal})
    write_artifact(
        ctx.w("picture.json"), "picture", {"layout": "single", "fit": "crop", "pre": [], "width": 1920, "height": 1080}
    )
    return ctx


def _events(ctx):
    buf = io.StringIO()
    ctx.events = Events(sinks=[buf], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["moves"], take=str(ctx.take), profile="t")
    assert run_stage(ctx, load_stages()["moves"])
    ctx.events.end_run(True, None)
    evs = [json.loads(x) for x in buf.getvalue().splitlines()]
    assert check_sequence(evs) == []
    return evs


@pytest.fixture(autouse=True)
def _validate(monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")  # artifacts and events checked against their schemas


def test_stage_writes_moves_and_agent_mind_events(tmp_path):
    ctx = _run_folder(tmp_path)
    evs = _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["style"] == "subtle" and doc["moves"]
    kinds = {m["kind"] for m in doc["moves"]}
    assert "punch-in" in kinds  # a push-in no longer leads into a punch-in (hard punches stay at 1.06x or less)
    cons = [e for e in evs if e["type"] == "considering"]
    dec = [e for e in evs if e["type"] == "decided"]
    assert len(cons) == len(dec) >= len(doc["moves"])
    ids = {m["id"] for m in doc["moves"]} | {d["id"] for d in doc["dissolves"]}  # soft cuts are decisions too
    assert {e["decision_id"] for e in dec if e.get("decision_id")} == ids
    for e in dec:
        assert e["reason"] and "confidence" in e
    for e in cons:
        assert e["candidates"] and e["criteria"]


def test_off_writes_no_moves_and_no_decisions(tmp_path):
    ctx = _run_folder(tmp_path, ["moves.style=off"])
    evs = _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["moves"] == [] and doc["cuts"] == []
    assert not [e for e in evs if e["type"] in ("considering", "decided")]


def test_profile_defaults():
    assert load("talking-head").get("moves.style") == "subtle"
    assert load("screen-tutorial").get("moves.style") == "subtle"
    assert load("short-vertical").get("moves.style") == "energetic"
    assert load("gameplay").get("moves.style") == "off"
    assert load("base").get("moves.over_headroom") == "cap"
    assert load("base").get("moves.cover_screen_cuts") is True


def test_no_other_stage_reads_a_moves_key():
    for name, st in load_stages().items():
        if name != "moves":
            assert not any(r == "moves" or r.startswith("moves.") for r in st.reads), name


def test_moves_keys_change_no_other_stage_key(tmp_path):
    """Changing any moves key re-keys only the moves stage before render (render and qa key on moves.json)."""
    stages = load_stages()
    a = _run_folder(tmp_path, ["moves.style=off"])
    over = ["render.width=1920", "render.height=1080", "moves.style=energetic", "moves.max_per_min=5"]
    prof = load("talking-head", hardware="cpu", overrides=[*over, "moves.over_headroom=warn", "moves.max_upscale=1.2"])
    b = Ctx(take=a.take, outdir=a.outdir, profile=prof)  # the same run folder, other moves keys
    upstream = [n for n in stages if n not in ("moves", "render", "qa", "package", "thumbnails", "shorts")]
    for n in upstream:
        assert cache_key(a, stages[n]) == cache_key(b, stages[n]), n
    assert cache_key(a, stages["moves"]) != cache_key(b, stages["moves"])


def test_qa_runs_the_moves_gates_and_notices(tmp_path):
    from rushes.stages.qa import NOTICE_SOURCES, picture_layer_gates

    ctx = _run_folder(tmp_path, src=(1920, 1080))  # 1080p on 1080p: punch-ins past the headroom, within max_upscale
    _events(ctx)
    gates, info = picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert gates == {
        "moves_smooth": True,
        "moves_softness": True,
        "moves_jump_cuts": True,
        "moves_cut_step": True,
        "moves_soft_pose": True,
    }
    assert 1.0 < info["moves"]["max_upscale"] <= 1.10
    assert any(e.artifact == "moves" for e in NOTICE_SOURCES)
    from rushes.stages.moves import notices

    assert any("effective upscale" in n for n in notices(read_artifact(ctx.w("moves.json"), "moves")))


def test_screen_main_stage_treats_every_cut_without_moving_the_picture(tmp_path):
    """A synthetic screen-main/camera take records how each screen cut is made, and moves nothing to hide one."""
    ctx = _run_folder(tmp_path, ["moves.max_per_min=1"], profile="screen-tutorial")
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    ing["cam"] = str(ctx.take / "cam.mp4")
    ing["offsets"] = {"main": 0.0, "cam": 0.0}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    ana = read_artifact(ctx.w("analysis.json"), "analysis")
    main = ana["rushes"]["main"]
    main["faces"] = [{"t": i / 2, "box": None, "frontal": False} for i in range(90)]
    main["face_stats"] |= {"found": 0.0, "present": 0.0, "median_box": None}
    cam = dict(main)
    cam["rush"] = "cam.mp4"
    cam["faces"] = [{"t": i / 2, "box": [0.4, 0.15, 0.2, 0.4], "frontal": True} for i in range(90)]
    cam["face_stats"] = {"samples": 90, "found": 1.0, "present": 1.0, "median_box": cam["faces"][0]["box"]}
    ana["rushes"]["cam"] = cam
    write_artifact(ctx.w("analysis.json"), "analysis", ana)
    write_artifact(
        ctx.w("salience.json"),
        "salience",
        {"source": "rules", "why": "test", "dropped": [], "sentences": salience_for(edl["pieces"], [0.0] * len(edl["pieces"]))},
    )
    evs = _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["cuts"] and doc["moves"] == []
    assert all(c["screen"] and (c.get("coverage") == "crossfade" or c["exempt"].startswith("plain cut")) for c in doc["cuts"])
    assert not any("overlay_pop" in c for c in doc["cuts"])
    assert not [e for e in evs if e.get("reason", "").startswith("jump cut left uncovered")]


def test_4k_source_moves_are_lossless(tmp_path):
    from rushes.stages.moves import notices

    ctx = _run_folder(tmp_path, src=(3840, 2160))
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["headroom"] == 2.0 and doc["moves"] and all(m["upscale"] <= 1.0 for m in doc["moves"])
    assert not notices(doc)


def test_review_pack_lists_moves_with_the_stage_ids(tmp_path):
    from rushes.review_pack import build, markdown

    ctx = _run_folder(tmp_path)
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    p = build(ctx.outdir, tmp_path / "pack")
    assert [e["id"] for e in p["moves"] if e["kind"] != "dissolve"] == [m["id"] for m in doc["moves"]]
    assert {e["id"] for e in p["moves"] if e["kind"] == "dissolve"} == {d["id"] for d in doc["dissolves"]}
    assert p["counts"]["moves"] == len(doc["moves"]) + len(doc["dissolves"]) and all(e["reason"] for e in p["moves"])
    assert "## Camera moves" in markdown(p)


@pytest.mark.parametrize(
    ("src", "size"),
    [((1280, 720), (1920, 1080)), ((1920, 1080), (1080, 1920)), ((3840, 2160), (1920, 1080))],
)
def test_draft_plans_the_same_moves_as_the_master(tmp_path, src, size):
    """The draft renders at 480p, but the moves are planned against the master's size, so it previews them as is."""
    from rushes.draft import draft_profile

    over = [f"render.width={size[0]}", f"render.height={size[1]}"]
    ctx = _run_folder(tmp_path, over, src=src)
    _events(ctx)
    master = read_artifact(ctx.w("moves.json"), "moves")
    ctx.profile = draft_profile(ctx.profile)
    assert int(ctx.p("render.height")) == 480 or size[1] <= 480
    _events(ctx)
    draft = read_artifact(ctx.w("moves.json"), "moves")
    assert draft["headroom"] == master["headroom"]
    assert draft["moves"] == master["moves"] and draft["cuts"] == master["cuts"]


@pytest.mark.parametrize("rotation", [90, -90, 270])
def test_rotated_phone_footage_uses_the_decoded_size(tmp_path, rotation):
    ctx = _run_folder(tmp_path, ["render.width=1080", "render.height=1920"], src=(1920, 1080))
    ing = read_artifact(ctx.w("ingest.json"), "ingest") | {"rotation": rotation}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    _events(ctx)
    assert read_artifact(ctx.w("moves.json"), "moves")["headroom"] == 1.0  # 1080x1920 decoded into 1080x1920


def test_without_salience_no_move_is_placed_and_it_says_why(tmp_path):
    ctx = _run_folder(tmp_path)
    ctx.w("salience.json").unlink()
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["moves"] == [] and any("salience" in w for w in doc["warnings"])


def test_the_profile_default_flow_keeps_the_camera_moving_and_passes_every_gate(tmp_path):
    from rushes.stages.qa import picture_layer_gates

    ctx = _run_folder(tmp_path, ["moves.flow=true"])
    evs = _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    flow = [m for m in doc["moves"] if m.get("flow")]
    assert doc["flow"] is True and doc["idle_s"] == 8.0 and flow
    assert {m["kind"] for m in flow} <= {"push-in", "pull-out", "drift"} and all(m["id"].startswith("move:") for m in flow)
    dec = {e["decision_id"] for e in evs if e["type"] == "decided" and e.get("decision_id")}
    assert {m["id"] for m in flow} <= dec
    gates, info = picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert all(gates.values()) and gates["moves_cut_step"], gates
    assert info["moves"]["max_cut_step"] <= 0.06 + 1e-9
    assert load("talking-head").get("moves.flow") is True


def test_the_reasons_name_the_moment_and_the_density_keys_are_recorded(tmp_path):
    ctx = _run_folder(tmp_path, ["moves.min_salience=0.6", "moves.min_gap_s=2"])
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert doc["min_salience"] == 0.6 and doc["min_gap_s"] == 2.0 and doc["max_per_min"] == 8.0
    assert doc["moves"] and all("'so we can see'" in m["reason"] and m["moment"]["score"] >= 0.6 for m in doc["moves"])


def test_the_stage_reads_delivery_from_the_voice_track(tmp_path):
    import numpy as np
    import soundfile as sf

    ctx = _run_folder(tmp_path)
    sf.write(str(ctx.w("voice.wav")), (0.1 * np.random.default_rng(1).standard_normal(16000 * 40)).astype("float32"), 16000)
    _events(ctx)
    assert read_artifact(ctx.w("moves.json"), "moves")["moves"]


def test_the_voice_track_is_a_moves_input_so_a_new_track_re_plans(tmp_path):
    import numpy as np
    import soundfile as sf

    ctx = _run_folder(tmp_path)
    st = load_stages()["moves"]
    assert ctx.w("voice.wav") not in st.input_paths(ctx)
    sf.write(str(ctx.w("voice.wav")), np.zeros(16000, "float32"), 16000)
    assert ctx.w("voice.wav") in st.input_paths(ctx)


def test_delivery_reads_a_48k_voice_track_in_blocks(tmp_path):
    import numpy as np
    import soundfile as sf

    from rushes.stages.moves import _voice_16k

    p = tmp_path / "v.wav"
    t = np.arange(48000 * 3) / 48000
    sf.write(str(p), (0.3 * np.sin(2 * np.pi * 200 * t)).astype("float32"), 48000)
    x = _voice_16k(p)
    assert abs(len(x) - 16000 * 3) <= 2 and x.dtype == np.float32


def test_the_moves_stage_hides_cuts_only_under_the_opaque_frames_of_a_span(tmp_path, monkeypatch):
    """The frame-exact opaque part (rushes.broll.opaque_frames), not a rounded fade: at 29.97 a frame in the entry
    fade is still translucent."""
    from rushes import broll as B  # noqa: PLC0415
    from rushes.stages import broll as SB  # noqa: PLC0415
    from rushes.stages.moves import _covered  # noqa: PLC0415

    ctx = _run_folder(tmp_path)
    fps = 30.0
    sp = {"id": "broll:x", "f0": 100, "f1": 400, "out0": 100 / fps, "out1": 400 / fps, "fade": 0.4}
    monkeypatch.setattr(SB, "load_spans", lambda _ctx: [sp])
    (a, b, sid, fade) = _covered(ctx)[0]
    assert (a, b) == B.opaque_frames(sp, fps) and sid == "broll:x" and fade == 0
    assert a > 100 + round(0.4 * fps)  # past the rounded-fade estimate: two frames of entry margin


def test_a_presenter_card_span_hides_no_cut_and_the_setting_is_part_of_the_key(tmp_path, monkeypatch):
    """screen+cam B-roll shows the A-roll in its card (camoverlay draws it without the moves): its cuts stay visible."""
    from rushes.stages import broll as SB  # noqa: PLC0415
    from rushes.stages.moves import _covered  # noqa: PLC0415

    sp = {"id": "broll:x", "f0": 100, "f1": 400, "out0": 100 / 30, "out1": 400 / 30, "fade": 0.4, "layout": "screen+cam"}
    monkeypatch.setattr(SB, "load_spans", lambda _ctx: [sp, {**sp, "id": "broll:y", "layout": "screen", "f0": 500, "f1": 800,
                                                              "out0": 500 / 30, "out1": 800 / 30}])  # fmt: skip
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    on = _run_folder(tmp_path / "a", ["camoverlay.enabled=true"])
    off = _run_folder(tmp_path / "b")
    assert [c[2] for c in _covered(on)] == ["broll:y"]  # the card span is left out, the plain screen span stays
    assert {c[2] for c in _covered(off)} == {"broll:x", "broll:y"}
    stage = load_stages()["moves"]
    assert cache_key(on, stage) != cache_key(off, stage)


def test_qa_wants_the_card_dissolve_for_a_cut_tagged_inside_a_presenter_card(tmp_path):
    import json  # noqa: PLC0415

    from rushes.stages.qa import picture_layer_gates  # noqa: PLC0415

    ctx = _run_folder(tmp_path, src=(1920, 1080))
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    cut = next(c for c in doc["cuts"] if c["exempt"] is None)
    cut["card"] = "broll:x"  # the planner's tag for a covered cut under a screen+cam span
    write_artifact(ctx.w("moves.json"), "moves", doc)
    Q = ctx.profile.section("qa")
    assert picture_layer_gates(ctx, Q)[0]["moves_jump_cuts"] is False  # camoverlay has not dissolved it
    cam = {"schema": "rushes.camoverlay/1", "reason": None, "style": "rounded", "rush": "main.mp4", "role": "main", "framing": {},
           "pieces": {}, "groups": [], "overlays": [], "dissolves": [{"f": cut["f"], "broll": "broll:x", "overlay": None, "frames": 0}]}  # fmt: skip
    ctx.w("camoverlay.json").write_text(json.dumps(cam))
    assert picture_layer_gates(ctx, Q)[0]["moves_jump_cuts"] is True


def test_the_cards_are_the_screen_cam_spans_while_camoverlay_draws_them_from_the_aroll(tmp_path, monkeypatch):
    from rushes.stages import broll as SB  # noqa: PLC0415
    from rushes.stages.moves import _cards  # noqa: PLC0415

    sp = {"id": "broll:x", "f0": 100, "f1": 400, "layout": "screen+cam"}
    monkeypatch.setattr(SB, "load_spans", lambda _ctx: [sp, {**sp, "id": "broll:y", "layout": "screen"}])
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _cards(_run_folder(tmp_path / "a", ["camoverlay.enabled=true"])) == [[100, 400, "broll:x"]]
    assert _cards(_run_folder(tmp_path / "b")) == []


def test_camoverlay_reads_the_card_cuts_from_the_moves_artifact(tmp_path):
    from rushes.stages.camoverlay import _card_cuts  # noqa: PLC0415

    ctx = _run_folder(tmp_path)
    _events(ctx)
    assert _card_cuts(ctx) == {}
    doc = read_artifact(ctx.w("moves.json"), "moves")
    cuts = [c for c in doc["cuts"] if c["exempt"] is None]
    for c in cuts[:2]:
        c["card"] = "broll:x"
    write_artifact(ctx.w("moves.json"), "moves", doc)
    assert _card_cuts(ctx) == {"broll:x": {c["f"] for c in cuts[:2]}}


def test_faceless_camera_has_no_screen_moves_or_cut_covers(tmp_path):
    ctx = _run_folder(tmp_path, ["screen.source=camera"], src=(3840, 2160))
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        sample["box"] = None
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert not doc["moves"]
    assert doc["cuts"] and not any(c.get("screen") for c in doc["cuts"])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("crop", [False, True], ids=["default", "crop_chrome"])
def test_screen_recording_keeps_one_view_over_every_cut(tmp_path, monkeypatch, crop):
    """Five cuts of a lossless desktop recording: the whole screen, or the same crop without its bars, start to end."""
    ctx = _run_folder(tmp_path, ["screen.crop_chrome=true"] if crop else [], src=(1920, 1080))
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        sample["box"] = None
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    desktop = fake_desktop((1920, 1080), (1100, 530))
    ImageDraw.Draw(desktop).text((340, 420), "Edit    View    Window    Help", fill="black", font_size=32)
    desktop.save(tmp_path / "desktop.png")
    cmd = ["ffmpeg", "-v", "error", "-loop", "1", "-framerate", "2", "-i", str(tmp_path / "desktop.png")]
    subprocess.run([*cmd, "-t", "40", "-c:v", "libx264rgb", "-crf", "0", "-threads", "2", str(ctx.take / "main.mp4")], check=True)
    monkeypatch.setattr("rushes.stages.moves.ocr_boxes", lambda _: ([], "heuristic"))
    _events(ctx)
    screen = read_artifact(ctx.w("screen.json"), "screen")
    assert screen["content_rect"] == [0, 150, 1832, 846]
    assert screen["chrome"]["samples"] == 7
    assert [d["source"] for d in screen["decisions"]] == ["screen"] * 5
    moves = read_artifact(ctx.w("moves.json"), "moves")["moves"]
    if not crop:  # bars nothing names: a plain drawing may be the program's own
        assert moves == [] and "nothing names the bars" in screen["chrome_crop"]["reason"]
        return
    assert [(m["f0"], m["f1"]) for m in moves] == [(0, 360), (360, 450), (450, 540), (540, 660), (660, 750)]
    for m in moves:
        assert m["kind"] == "screen-reframe" and m["ease"] == "hold"
        assert m["scale0"] == m["scale1"] == 1.276596
        assert m["centre"] == [[0.477083, 0.530556]] * 2


def test_the_close_up_key_reaches_the_plan_and_qa_accepts_it(tmp_path):
    from rushes.stages.qa import picture_layer_gates

    over = ["moves.close_up=1.3", "moves.min_cut_step=0.15", "moves.max_upscale=1.35", "moves.flow=true"]
    ctx = _run_folder(tmp_path, over, src=(3840, 2160))
    evs = _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    close = [m for m in doc["moves"] if m.get("close")]
    assert close and {m["scale1"] for m in close} == {1.3} and doc["close_up"] == 1.3 and doc["min_cut_step"] == 0.15
    assert any(e["type"] == "decided" and e.get("reason", "").startswith("close-up on a key point") for e in evs)
    gates, info = picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert gates["moves_cut_step"] and info["moves"]["close_ups"] == len(close)
