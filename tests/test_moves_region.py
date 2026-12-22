"""Region punch-ins (#412): moves.style = "energetic" zooms quickly onto the box where something happens on screen,
inside the planned frames, never past the source edge, and qa checks the resolution left after the zoom."""

import subprocess

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.picture import moves as M
from rushes.render.camera import clamp_centre, rect, sample

from .conftest import has_ffmpeg
from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
from .test_moves_stage import _events, _run_folder

BOX = [0.68, 0.18, 0.083, 0.111]  # 160 x 120 px of a 1920 x 1080 picture


def _plan(style="energetic", events=None, src=(1920, 1080), durs=(6.0,), **kw):  # noqa: ANN001, ANN202
    pieces = make_pieces(list(durs))
    ev = events if events is not None else [{"t0": pieces[0]["src0"] + 2.0, "t1": pieces[0]["src0"] + 3.5, "box": BOX,
                                              "strength": 0.6, "reason": "the on-screen action"}]  # fmt: skip
    c = cfg(style=style, headroom=1.0, flow=True, min_cut_step=0.12, min_gap_s=None, region_events=ev, source_size=list(src),
            screen_pieces=[])  # as the stage gives it: no screen piece, so a faceless piece is a camera picture  # fmt: skip
    faces = [{"t": t / 2, "box": None, "frontal": False} for t in range(40)]  # a face engine that sees no face
    return pieces, M.plan(pieces, words_for(pieces), faces, FPS, c | kw, sentences=sentences_for(pieces),
                          salience=salience_for(pieces, [0.0] * len(pieces)))  # fmt: skip


def _region(plan: M.Plan) -> list[dict]:
    return [m for m in plan.moves if m["kind"] == M.REGION]


def _lands_on_the_box(m: dict, pieces: list[dict], box: list[float], t: float) -> None:
    """At the event time the box is inside the crop, near its centre, and the crop inside the picture."""
    sc, cx, cy = sample(M.segments([m]), pieces[-1]["f1"])
    f = round((t - pieces[0]["src0"]) * FPS)
    assert sc[f] >= M.REGION_MIN
    x, y, w, h = rect(sc[f], cx[f], cy[f])
    assert 0.0 <= x and 0.0 <= y and x + w <= 1.0 + 1e-9 and y + h <= 1.0 + 1e-9  # never past the source edge
    bx, by, bw, bh = box
    assert x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h  # the whole box is in the view
    want = clamp_centre((bx + bw / 2, by + bh / 2), sc[f])  # centred on the box as far as the picture edge allows
    assert abs(cx[f] - want[0]) < 0.01 and abs(cy[f] - want[1]) < 0.01


def test_energetic_punches_in_on_the_event_box_inside_the_piece():
    pieces, plan = _plan()
    (m,) = _region(plan)
    assert pieces[0]["f0"] <= m["f0"] < m["f1"] <= pieces[0]["f1"]  # inside the planned frames
    assert 1.15 <= max(q[1] for q in m["path"]) <= 1.5
    _lands_on_the_box(m, pieces, BOX, pieces[0]["src0"] + 2.5)
    assert "region punch-in" in m["reason"] and m["id"].startswith("move:")
    gates, info = M.gates(plan.doc())
    assert all(gates.values()), (gates, info)
    assert gates["moves_region_resolution"] and info["moves"]["region_punches"] == 1


def test_subtle_plans_no_region_punch_and_its_plan_is_unchanged():
    _, with_events = _plan("subtle")
    _, without = _plan("subtle", events=[])
    assert not _region(with_events) and with_events.doc() == without.doc()
    assert "moves_region_resolution" not in M.gates(with_events.doc())[0]


def test_a_box_at_the_edge_keeps_the_crop_inside_the_picture():
    corner = [0.9, 0.85, 0.08, 0.1]
    pieces, plan = _plan(events=[{"t0": 3.0, "t1": 4.0, "box": corner, "strength": 1.0, "reason": "a corner"}])
    (m,) = _region(plan)
    _lands_on_the_box(m, pieces, corner, 3.5)


def test_the_source_resolution_caps_the_zoom_and_a_low_one_gets_none():
    _, plan = _plan(src=(1280, 720))  # 720 lines: any zoom would leave fewer than 720
    assert not _region(plan)
    assert any("720-line source allows 1.00x" in c["reason"] for c in plan.considered)
    _, plan = _plan(src=(1920, 1000))
    (m,) = _region(plan)
    assert max(q[1] for q in m["path"]) == pytest.approx(1000 / 720, abs=1e-6)


def test_qa_fails_a_region_punch_that_leaves_too_few_source_lines():
    _, plan = _plan()
    doc = plan.doc()
    assert M.gates(doc)[0]["moves_region_resolution"]
    doc["source_size"] = [1280, 720]
    gates, info = M.gates(doc)
    assert not gates["moves_region_resolution"] and info["moves"]["coarse_region_punches"] == [_region(plan)[0]["id"]]
    doc.pop("source_size")
    assert not M.gates(doc)[0]["moves_region_resolution"]  # an unknown source is no proof


def test_a_vetoed_region_punch_is_left_out():
    _, plan = _plan()
    (m,) = _region(plan)
    _, again = _plan(vetoes=[{"kind": M.REGION, "t": round(m["src0"], 3), "hide": True}])
    assert not _region(again) and any("vetoed in review" in c["reason"] for c in again.considered)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_stage_finds_a_blinking_box_on_a_synthetic_clip_and_zooms_onto_it(tmp_path):
    """A synthetic game capture: a still picture where a 160 x 120 box blinks from 2.0 to 3.5 s."""
    ctx = _run_folder(tmp_path, ["moves.style=energetic", "screen.source=camera"], src=(1920, 1080))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    piece = {"rush": "main", "src0": 0.0, "src1": 6.0, "out0": 0.0, "out1": 6.0, "f0": 0, "f1": 180, "sids": [0]}
    edl |= {"pieces": [piece], "runtime": 6.0, "kept_sentences": [0]}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for s in analysis["rushes"]["main"]["faces"]:
        s["box"] = None
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    x, y, w, h = 1306, 194, 160, 120
    blink = "between(t,2,3.5)*lt(mod(t+0.125,0.5),0.25)"
    lavfi = f"color=c=0x303840:s=1920x1080:r=20:d=6,drawbox=x={x}:y={y}:w={w}:h={h}:color=white:t=fill:enable='{blink}'"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", lavfi, "-c:v", "libx264rgb", "-crf", "0", "-threads",
                    "2", str(ctx.take / "main.mp4")], check=True)  # fmt: skip
    _events(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    (m,) = [m for m in doc["moves"] if m["kind"] == M.REGION]
    box = [x / 1920, y / 1080, w / 1920, h / 1080]
    assert all(abs(a - b) < 0.02 for a, b in zip(m["box"], box)), (m["box"], box)  # found from the picture alone
    _lands_on_the_box(m, [piece], box, 2.75)
    assert doc["source_size"] == [1920, 1080]
    assert all(M.gates(doc)[0].values())


def test_loud_reaction_targets_the_face_at_the_peak_and_is_reviewable():
    import numpy as np

    from rushes.picture.prosody import sentence_prosody

    from .test_moves import face_track

    pieces = make_pieces([8.0])
    sentences = [{"id": k, "t0": k + 1, "t1": k + 2, "text": "A point"} for k in range(7)]
    env = np.full(900, -30.0)
    env[440:465] = -10
    env[450] = -5
    pro = sentence_prosody(sentences, [], env, None)
    faces = face_track(pieces, rate=5)
    for f in faces:
        if 4.2 <= f["t"] <= 4.8:
            f["box"] = BOX

    def plan(style="energetic", **kw):
        options = cfg(style=style, source_size=[1920, 1080], screen_pieces=[]) | kw
        return M.plan(pieces, [], faces, FPS, options, sentences=sentences, salience=[], prosody=pro)

    (move,) = plan().moves
    assert move["kind"] == "reaction-punch-in" and "loudness peak" in move["reason"]
    _lands_on_the_box(move, pieces, BOX, 4.5)
    assert move["f0"] == round((4.5 - 1 - M.REGION_EASE_S) * FPS)
    assert all(M.gates(plan().doc())[0].values())
    assert not plan("subtle").moves
    assert not plan(source_size=[1280, 720]).moves
    assert not plan(screen_pieces=[0]).moves
    anchor = {"kind": move["kind"], "t": move["src0"]}
    assert not plan(vetoes=[anchor | {"hide": True}]).moves
    (changed,) = plan(vetoes=[anchor | {"scale": 1.2, "centre": [0.5, 0.5]}]).moves
    assert max(q[1] for q in changed["path"]) == pytest.approx(1.2)
    assert changed["id"] == move["id"] and changed["rev"] != move["rev"]
    assert all(M.gates(plan(vetoes=[anchor | {"scale": 1.2}]).doc())[0].values())


@pytest.mark.parametrize(("fps", "height"), [(24, 1080), (30, 1000)])
def test_box_zoom_respects_the_rate_and_resolution_at_stored_precision(fps, height):
    pieces = make_pieces([6.0])
    pieces[0]["f1"] = 6 * fps
    event = {"t0": 3.0, "t1": 4.0, "box": BOX}
    options = cfg(style="energetic", screen_pieces=[], region_events=[event], source_size=[1920, height])
    plan = M.plan(pieces, [], [], fps, options, salience=[])
    (move,) = _region(plan)
    assert height / max(q[1] for q in move["path"]) >= M.MIN_CROP_LINES
    assert all(M.gates(plan.doc())[0].values())
