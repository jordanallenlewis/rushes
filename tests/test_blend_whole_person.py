"""#1000: a cut is blended only where the whole person is in the same place on both sides. A face that holds still says
nothing about the hands: blended, they are seen twice."""

import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.picture import moves as M
from rushes.stages.moves import blend_check, join_motion

from .conftest import has_ffmpeg
from .test_moves import FPS, cfg, make_pieces, plan_, words_for
from .test_moves_covers import box, plan
from .test_moves_no_small_steps import _jumping_track

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H = 640, 360
SKIN, SHIRT, WALL = (176, 132, 108), (150, 140, 132), (96, 104, 112)


def person(hand=(0.40, 0.80), mouth=2, light=0, noise=0, seed=0, skin=SKIN):
    """A speaker in a medium shot: head, shoulders, and one hand of about 90 px at 1080p in front of the shirt."""
    im = Image.new("RGB", (W, H), WALL)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((210, 200, 430, 400), 40, fill=SHIRT)
    d.ellipse((275, 70, 365, 190), fill=SKIN)
    d.ellipse((308, 158 - mouth // 2, 332, 158 + mouth), fill=(90, 40, 40))
    x, y = hand[0] * W, hand[1] * H
    d.ellipse((x - 16, y - 20, x + 16, y + 20), fill=skin)
    a = np.asarray(im).astype(int) + light
    if noise:
        a = a + np.random.default_rng(seed).normal(0, noise, a.shape)
    return np.clip(a, 0, 255).astype(np.uint8)


def small(a):
    return np.asarray(Image.fromarray(a).resize((160, 90), Image.Resampling.BOX))


FACE = [275 / W, 70 / H, 90 / W, 120 / H]


def distance(before, after, faces=(FACE,)):
    return M.hand_distance([small(x) for x in before], [small(x) for x in after], list(faces))


# -------------------------------------------------------------------------------------------------------- the measure
def test_a_hand_in_another_place_is_seen_where_the_whole_picture_hardly_changes():
    a, b = person(), person(hand=(0.55, 0.70))
    gray = [np.asarray(Image.fromarray(small(x)).convert("L")) for x in (a, b)]
    assert M.pose_distance(*gray) < M.POSE_MATCH, "the share of the whole picture says nothing moved"
    assert distance([a], [b]) >= M.HAND_MATCH


def test_a_hand_as_bright_as_the_shirt_is_seen_by_its_colour():
    skin = (168, 134, 120)
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]  # noqa: E731
    assert abs(lum(skin) - lum(SHIRT)) < 3
    assert distance([person(skin=skin)], [person(hand=(0.55, 0.70), skin=skin)]) >= M.HAND_MATCH


@pytest.mark.parametrize(
    "other",
    [dict(mouth=22), dict(light=20), dict(noise=6), dict(hand=(0.402, 0.803)), dict(mouth=10, light=-15, noise=4)],
    ids=["mouth", "light", "noise", "nearly the same place", "all of it"],
)
def test_a_moving_mouth_light_and_noise_are_no_moving_hand(other):
    assert distance([person(noise=other.get("noise", 0), seed=1)], [person(**other)]) < M.HAND_MATCH


@pytest.mark.parametrize(("a", "b"), [((290, 190), (350, 190)), ((320, 160), (320, 300)), ((300, 180), (335, 185))])
def test_a_hand_at_the_chin_or_the_mouth_is_seen(a, b):
    def touching(x, y):
        im = Image.fromarray(person())
        ImageDraw.Draw(im).ellipse((x - 16, y - 20, x + 16, y + 20), fill=(150, 104, 84))
        return np.asarray(im)

    assert distance([touching(*a)], [touching(*b)]) >= M.HAND_MATCH


def test_a_small_hand_in_a_wide_shot_is_seen():
    def wide(x, y):
        a = Image.fromarray(person())
        ImageDraw.Draw(a).ellipse((x - 10, y - 13, x + 10, y + 13), fill=SKIN)  # 60 px wide at 1080p
        return np.asarray(a)

    assert distance([wide(500, 300)], [wide(540, 280)]) >= M.HAND_MATCH


def test_frames_that_cannot_be_compared_give_no_measure():
    assert M.hand_distance([], [small(person())]) is None
    assert M.hand_distance([np.zeros((9, 16, 3), np.uint8)], [small(person())]) is None


# ------------------------------------------------------------------------------------------------- recorded and planned
def film(path, frame, seconds=3.0, fps=30):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    cmd += ["-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, input=b"".join(frame(i).tobytes() for i in range(round(seconds * fps))), check=True)


def waving(i):
    """The hand rests, goes up between 1.4 s and 1.8 s, and stays up."""
    k = min(1.0, max(0.0, (i / 30 - 1.4) / 0.4))
    return person(hand=(0.40 + 0.15 * k, 0.80 - 0.10 * k), noise=2, seed=i)


FACES = [{"t": i / 4, "box": FACE, "frontal": True} for i in range(40)]
CUT = [{"rush": "main", "src0": 0.2, "src1": 1.0}, {"rush": "main", "src0": 1.9, "src1": 2.8}]


@needs_ffmpeg
def test_moving_hands_at_the_cut_do_not_choose_the_blend(tmp_path):
    """The recording is measured as the stage does it, and the face stays exactly where it is."""
    film(tmp_path / "moving.mp4", waving)
    film(tmp_path / "still.mp4", lambda i: person(noise=2, seed=i))
    pieces = make_pieces([3.0] * 5)
    faces = _jumping_track(pieces, 3, 0.0035)  # 6.7 px: the face alone would be blended
    chosen = {}
    for name in ("moving", "still"):
        hands = {}
        body = join_motion({"main": str(tmp_path / f"{name}.mp4")}, CUT, 30.0, (W, H), set(), None, hands)
        assert body[1] < M.POSE_MATCH
        motion = {"join_motion": {k: body[1] for k in range(1, 5)}, "join_hands": {k: hands[1] for k in range(1, 5)}}
        kw = {"chapters": [{"t": pieces[3]["out0"], "title": "two"}]}
        p = plan_(pieces, words_for(pieces), faces, FPS, cfg(min_cut_step=0.12, **motion), **kw)
        chosen[name] = [d for d in p.dissolves if d["f"] == pieces[3]["f0"]]
        assert M.gates(p.doc())[0]["moves_soft_pose"]
        if name == "moving":
            assert any("no morph cut" in c["reason"] and "hand" in c["reason"] for c in p.considered)
    assert chosen["moving"] == []
    assert [d["frames"] for d in chosen["still"]] == [M.MORPH_FRAMES], "hands that rest: the blend still hides the jump"
    assert chosen["still"][0]["hands"] < M.HAND_MATCH


@needs_ffmpeg
def test_hands_that_move_during_the_blend_count(tmp_path):
    """At the cut itself the hand is back in place; three frames earlier, which are mixed too, it was not."""
    film(tmp_path / "a.mp4", lambda i: person(hand=(0.55, 0.70) if 24 <= i < 28 else (0.40, 0.80)))
    ing = {"main": str(tmp_path / "a.mp4")}
    pieces = [{"rush": "main", "src0": 0.2, "src1": 1.0}, {"rush": "main", "src0": 1.9, "src1": 2.8}]
    hands = {}
    assert join_motion(ing, pieces, 30.0, (W, H), set(), None, hands)[1] < 0.002
    assert hands[1] >= M.HAND_MATCH


def test_a_cut_nobody_could_look_at_is_not_blended():
    pieces, boxes = make_pieces([3.0] * 3), [box(), box(0.004), box(0.004)]
    assert len(plan(pieces, boxes, join_motion={1: 0.0, 2: 0.0}).dissolves) == 1
    p = plan(pieces, boxes, join_motion={2: 0.0})
    assert p.dissolves == []
    assert "could not be compared" in {c["f"]: c for c in p.cuts}[pieces[1]["f0"]]["exempt"]


@needs_ffmpeg
@pytest.mark.parametrize("chapter, starts", [(0.6, False), (0.8, False), (0.8, True)])
def test_only_motion_inside_each_dissolve_counts(tmp_path, chapter, starts):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.moves import moves

    from .test_moves_stage import _run_folder

    ctx = _run_folder(
        tmp_path,
        [
            "screen.source=camera",
            'transitions.cut={style="dissolve", duration_s=0.2}',
            f'transitions.chapter={{style="dissolve", duration_s={chapter}}}',
        ],
        src=(W, H),
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = make_pieces([3.0] * (3 if starts else 2), gaps=[0, 1, 1])
    if starts:
        edl["chapters"] = [{"t": 6.0, "title": "Two"}]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ctx.w("salience.json").unlink()
    high, low = person(hand=(0.55, 0.70)), person()
    film(ctx.take / "main.mp4", lambda i: high if i < 81 or 180 <= i < 201 else low, seconds=11 if starts else 7)
    ctx.stage = "moves"
    moves(ctx)
    doc = read_artifact(ctx.w("moves.json"), "moves")
    assert [(d["piece"], d["frames"]) for d in doc["dissolves"]] == [(1, 6)]
    if starts:
        assert doc["cuts"][1]["hands"] >= M.HAND_MATCH


def test_an_approved_dissolve_over_moving_hands_stays_a_cut():
    pieces, boxes = make_pieces([3.0] * 3), [box()] * 3
    ask = dict(asked_dissolve={"beat:1/join": 1}, asked_frames=8, join_motion={1: 0.0, 2: 0.0})
    assert [d["f"] for d in plan(pieces, boxes, join_hands={1: 0.0}, **ask).dissolves] == [pieces[1]["f0"]]
    p = plan(pieces, boxes, join_hands={1: 0.6}, headroom=0.9, **ask)
    assert p.dissolves == [] and p.odd["beat:1/join"][0] == "not_possible"


# --------------------------------------------------------------------------------------------------- hidden another way
def test_moving_hands_are_hidden_another_way_by_a_closer_picture():
    pieces, boxes = make_pieces([3.0] * 3), [box(), box(0.004), box(0.004)]
    kw = dict(join_motion={1: 0.01, 2: 0.0}, join_hands={1: 0.6, 2: 0.0})
    p = plan(pieces, boxes, headroom=2.0, min_cut_step=0.12, **kw)
    (m,) = p.moves
    assert m["cover"] == "closer" and m["piece"] == 1 and m["scale0"] == m["scale1"] == 1.12
    assert "hand" in m["reason"] and p.dissolves == []
    gates, info = M.gates(p.doc())
    assert all(gates.values()), (gates, info)
    # the source has no pixels to spare: a straight cut, and it says why
    p = plan(pieces, boxes, headroom=1.0, min_cut_step=0.12, **kw)
    assert p.moves == [] and p.dissolves == []
    assert "hand" in {c["f"]: c for c in p.cuts}[pieces[1]["f0"]]["exempt"]
    # small steps allowed: the ordinary reframe
    (m,) = plan(pieces, boxes, headroom=1.0, min_cut_step=0, **kw).moves
    assert m["cover"] == "static" and m["scale1"] == M.STYLES["subtle"].cover


# -------------------------------------------------------------------------------------------------------- the last check
def test_qa_fails_a_plan_that_blends_moving_hands():
    pieces, boxes = make_pieces([3.0] * 3), [box(), box(0.004), box(0.004)]
    doc = plan(pieces, boxes, join_motion={1: 0.0, 2: 0.0}, join_hands={1: 0.1, 2: 0.0}).doc()
    assert M.gates(doc)[0]["moves_soft_pose"]
    doc["dissolves"][0]["hands"] = 0.6
    gates, info = M.gates(doc)
    assert not gates["moves_soft_pose"] and info["moves"]["mixed_pose_dissolves"] == [doc["dissolves"][0]["f"]]


@needs_ffmpeg
def test_qa_looks_at_the_recording_and_not_at_what_the_plan_says(tmp_path):
    film(tmp_path / "moving.mp4", waving)
    ing = {"main": str(tmp_path / "moving.mp4")}
    blend = {"piece": 1, "f": 24, "frames": 8, "out0": 0.8}
    (bad,) = blend_check(ing, CUT, 30.0, (W, H), [blend], FACES)
    assert bad["f"] == 24 and bad["hands"] >= M.HAND_MATCH
    assert blend_check(ing, CUT, 30.0, (W, H), [blend | {"screen": True}], FACES, {0, 1}) == []
    film(tmp_path / "still.mp4", lambda i: person(noise=2, seed=i))
    assert blend_check({"main": str(tmp_path / "still.mp4")}, CUT, 30.0, (W, H), [blend], FACES) == []


@needs_ffmpeg
def test_the_final_check_fails_the_gate_on_the_recording(tmp_path):
    from pathlib import Path

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.qa import QARun, blended_hands

    film(tmp_path / "moving.mp4", waving)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=load("talking-head", hardware="cpu"))
    arts = {
        "work/edl.json": {"fps": 30.0, "out_fps": 30.0, "pieces": CUT},
        "work/ingest.json": {"main": str(tmp_path / "moving.mp4"), "width": W, "height": H},
        "work/moves.json": {"dissolves": [{"piece": 1, "f": 24, "frames": 8, "pose_px": 1.0}]},
        "work/analysis.json": {"rushes": {"main": {"face_engine": "yunet", "faces": FACES}}},
        "work/screen.json": {"decisions": []},
    }
    r = QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={}, gates={"moves_soft_pose": True}, _arts=arts)
    blended_hands(r)
    assert r.gates["moves_soft_pose"] is False
    assert r.info["moves"]["mixed_pose_dissolves"] == [24] and r.info["moves"]["blended_hands"][0]["hands"] >= M.HAND_MATCH


def test_the_stage_hands_the_measure_to_the_planner_and_qa_runs_its_own(tmp_path, monkeypatch):
    from rushes.stages import moves, qa

    from .test_moves_stage import _run_folder

    ctx, seen = _run_folder(tmp_path), {}

    def measured(ing, pieces, fps, src, screens, d, hands, side, faces):
        hands[1] = 0.9
        seen["faces"], seen["side"] = faces, side
        return {k: 0.0 for k in range(1, len(pieces))}

    real = M.plan
    monkeypatch.setattr(moves, "join_motion", measured)
    monkeypatch.setattr(moves.M, "plan", lambda *a, **k: seen.update(cfg=a[4]) or real(*a, **k))
    ctx.stage = "moves"
    moves.moves(ctx)
    assert seen["cfg"]["join_hands"] == {1: 0.9} and seen["faces"] and seen["side"] >= M.MORPH_FRAMES // 2
    ran = []
    monkeypatch.setattr(qa, "blended_hands", lambda r: ran.append(r))
    monkeypatch.setattr(qa, "picture_layer_gates", lambda ctx, Q: ({}, {}))
    qa.picture_layer_family(qa.QARun(ctx=ctx, Q={}, master=tmp_path / "x", probe={}))
    assert ran and qa.picture_layer_family in qa.GATE_FAMILIES


def test_frames_that_cannot_be_read_are_said(tmp_path):
    (tmp_path / "broken.mp4").write_bytes(b"no film")
    blend = {"piece": 1, "f": 24, "frames": 8}
    assert blend_check({"main": str(tmp_path / "broken.mp4")}, CUT, 30.0, (W, H), [blend], FACES) == [{"f": 24, "unread": True}]


def test_a_missing_frame_inside_the_dissolve_leaves_the_cut_unmeasured(tmp_path, monkeypatch):
    from rushes.stages import moves

    clip = tmp_path / "take.mp4"
    clip.touch()
    still = Image.fromarray(person())
    monkeypatch.setattr(moves, "_screen_frames", lambda *a, **kw: [still, None, still, still])
    hands = {}
    assert join_motion({"main": str(clip)}, CUT, FPS, (W, H), set(), hands=hands, side=2) == {}
    assert not hands


@needs_ffmpeg
@pytest.mark.parametrize("rate, out", [(25, 25.0), (25, 30.0), (25, 24.0), (30, 24.0), (24, 30.0), (30, 60.0)])
def test_plan_and_check_read_the_frames_of_the_kept_parts_at_every_rate(tmp_path, rate, out):
    """Another picture lies between the two parts. The person is still, so the blend is fine: neither side may read the other
    picture, also where the video has another number of frames a second than its recording."""
    from rushes.stages.cut import place

    a, b, c, d = 20, 40, 47, 70  # kept: frames a..b and c..d
    clip = tmp_path / "between.mp4"
    other = np.full((H, W, 3), (20, 40, 160), np.uint8)
    film(clip, lambda i: person() if a <= i < b or c <= i < d else other, seconds=80 / rate, fps=rate)
    pieces = place([{"src0": round(x / rate, 4), "src1": round(y / rate, 4)} for x, y in ((a, b), (c, d))], out)
    ing, hands = {"main": str(clip), "fps": float(rate)}, {}
    pose = join_motion(ing, pieces, out, (W, H), set(), None, hands, 4, [])
    assert pose[1] <= M.POSE_MATCH and hands[1] < M.HAND_MATCH
    assert blend_check(ing, pieces, out, (W, H), [{"piece": 1, "f": pieces[1]["f0"], "frames": 8}], FACES) == []


@pytest.mark.parametrize(("a", "b"), [((300, 162), (333, 162)), ((322, 160), (322, 193)), ((318, 166), (351, 150))])
def test_a_small_hand_that_passes_over_the_mouth_is_no_lips(a, b):
    """84 px wide at 1080p. Only what stays inside the mouth is taken for lips."""

    def over(x, y):
        im = Image.fromarray(person(noise=2, seed=x))
        ImageDraw.Draw(im).ellipse((x - 14, y - 17, x + 14, y + 17), fill=(156, 110, 90))
        return np.asarray(im)

    assert distance([over(*a)], [over(*b)]) >= M.HAND_MATCH


@needs_ffmpeg
def test_the_final_check_says_when_it_could_not_look(tmp_path):
    from pathlib import Path

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.qa import QARun, blended_hands

    (tmp_path / "broken.mp4").write_bytes(b"no film")
    arts = {
        "work/edl.json": {"fps": 30.0, "out_fps": 30.0, "pieces": CUT},
        "work/ingest.json": {"main": str(tmp_path / "broken.mp4"), "width": W, "height": H},
        "work/moves.json": {"dissolves": [{"piece": 1, "f": 24, "frames": 8, "pose_px": 1.0}]},
        "work/analysis.json": {"rushes": {"main": {"face_engine": "yunet", "faces": FACES}}},
        "work/screen.json": {"decisions": []},
    }
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=load("talking-head", hardware="cpu"))
    r = QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={}, gates={"moves_soft_pose": True}, _arts=arts)
    blended_hands(r)
    assert r.gates["moves_soft_pose"] is True and any("could not be read" in n for n in r.notices)


@needs_ffmpeg
@pytest.mark.parametrize("name", ["a.mts", "late.mp4"])
def test_the_check_reads_the_right_frames_of_a_file_whose_clock_starts_late(tmp_path, name):
    """A camera's .mts also has no index: a seek landed on a key frame far behind the join."""
    from rushes.stages.moves import join_windows

    film(tmp_path / "a.mp4", lambda i: np.full((H, W, 3), 40 + i, np.uint8), seconds=6.0)
    clip = tmp_path / name
    late = ["-output_ts_offset", "2.5"] if name == "late.mp4" else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp_path / "a.mp4"), "-c", "copy", *late, str(clip)], check=True)
    pieces = [{"src0": 1.0, "src1": 2.0}, {"src0": 4.0, "src1": 5.0}]
    before, after = join_windows({"main": str(clip), "fps": 30.0}, pieces, 30.0, (W, H), 1, 2)
    got = [round(float(np.asarray(x).mean())) for x in (*before, *after)]
    assert got == pytest.approx([40 + 59, 40 + 58, 40 + 120, 40 + 121], abs=1.5)


# ----------------------------------------------------------------------------------- approved: one person or none in it
SCENERY = np.dstack([np.tile(np.linspace(a, b, W), (H, 1)) for a, b in ((30, 220), (90, 160), (200, 40))]).astype(np.uint8)
SEA = SCENERY[:, ::-1]


def seen(spans):
    """A face track that has a face only inside ``spans`` (seconds of the recording)."""
    return [{"t": i / 4, "box": FACE if any(a <= i / 4 < b for a, b in spans) else None, "frontal": True} for i in range(40)]


def approved(tmp_path, first, second, faces, screens=(), rush=("main", "main"), side=4, **opts):
    """The plan and the last check of an approved dissolve from ``first`` (0 to 3 s) to ``second`` (4 to 7 s)."""
    clip = tmp_path / "take.mp4"
    film(clip, lambda i: first if i < 105 else second, seconds=8.0)
    ing = {"main": str(clip), "fps": 30.0}
    pieces = [
        {"rush": r, "src0": a, "src1": a + 3, "out0": 3.0 * k, "out1": 3.0 * k + 3, "f0": 90 * k, "f1": 90 * k + 90}
        for k, (r, a) in enumerate(zip(rush, (0.0, 4.0)))
    ]
    hands = {}
    body = join_motion(ing, pieces, 30.0, (W, H), set(screens), None, hands, side, faces)
    ask = dict(asked_dissolve={"beat:1/join": 1}, asked_frames=8, join_motion=body, join_hands=hands)
    p = M.plan(pieces, words_for(pieces), faces, 30.0, cfg(screen_pieces=list(screens), **ask, **opts))
    doc = p.doc()
    return p, M.gates(doc)[0]["moves_soft_pose"], blend_check(ing, pieces, 30.0, (W, H), doc["dissolves"], faces, screens)


@needs_ffmpeg
@pytest.mark.parametrize(
    ("first", "second", "faces", "more"),
    [
        (person(), SCENERY, seen([(0, 3.5)]), {}),
        (SCENERY, person(), seen([(3.5, 8)]), {}),
        (SEA, SCENERY, seen([]), {}),
        (person(), SCENERY, seen([(0, 3.5)]), {"screens": (1,)}),
        (SEA, SCENERY, seen([]), {"screens": (0, 1)}),
        (person(), SCENERY, seen([(0, 8)]), {"screens": (0, 1)}),
        (person(), person(hand=(0.55, 0.70)), seen([(0, 8)]), {"rush": ("main", "cam")}),
    ],
    ids=["speaker to view", "view to speaker", "two views", "speaker to screen", "two screens", "presenter on screens", "another camera"],
)  # fmt: skip
def test_an_approved_blend_without_one_person_on_both_sides_passes_the_last_check(tmp_path, first, second, faces, more):
    """Another picture is what such a blend shows; only one person in two places is a fault."""
    p, plan_ok, bad = approved(tmp_path, first, second, faces, **more)
    assert [d["f"] for d in p.dissolves if d.get("approved")] == [90] and "beat:1/join" not in p.odd
    assert plan_ok and bad == []


@needs_ffmpeg
def test_an_approved_blend_of_one_person_is_judged_also_in_a_part_that_mostly_shows_something_else(tmp_path):
    """The speaker shows on both sides of the cut, but only at the end of the first part."""
    moved = person(hand=(0.55, 0.70))
    for faces in (seen([(0, 8)]), seen([(2.5, 8)])):
        p, plan_ok, _ = approved(tmp_path, person(), moved, faces)
        assert p.dissolves == [] and p.odd["beat:1/join"][0] == "not_possible" and plan_ok
        p, plan_ok, bad = approved(tmp_path, person(), person(), faces)
        assert len(p.dissolves) == 1 and plan_ok and bad == []


def test_a_short_shot_between_face_samples_still_checks_the_speaker():
    pieces = make_pieces([0.3, 3.0], gaps=[0.1, 0.6])
    faces = seen([(0, 4)])[::2]
    ask = cfg(style="off", house_cut=("dissolve", 0.4), join_motion={1: 0.2})
    assert not M.plan(pieces, words_for(pieces), faces, FPS, ask).dissolves


@needs_ffmpeg
def test_a_speaker_entering_late_between_sparse_face_samples_is_checked(tmp_path):
    first = person()
    second = np.roll(first, 96, axis=1)
    film(tmp_path / "take.mp4", lambda i: SCENERY if i < 60 else first if i < 90 else second, seconds=7)
    ing = {"main": str(tmp_path / "take.mp4"), "fps": FPS}
    pieces = make_pieces([3.0, 3.0], gaps=[0, 1])
    faces = seen([(2, 7)])[::2]
    for sample in faces:
        if sample["t"] >= 4 and sample["box"]:
            sample["box"] = [FACE[0] + 96 / W, *FACE[1:]]
    hands = {}
    body = join_motion(ing, pieces, FPS, (W, H), set(), None, hands, 6, faces)
    assert body[1] > M.POSE_MATCH
    ask = cfg(style="off", house_cut=("dissolve", 0.4), asked_dissolve={"beat:1/join": 1}, join_motion=body, join_hands=hands)
    p = M.plan(pieces, words_for(pieces), faces, FPS, ask)
    assert not p.dissolves and "speaker" in p.odd["beat:1/join"][1]
    blend = {"piece": 1, "f": 90, "frames": 12, "approved": True}
    (bad,) = blend_check(ing, pieces, FPS, (W, H), [blend], faces)
    assert bad["pose"] > M.POSE_MATCH


@needs_ffmpeg
def test_turning_moves_off_still_checks_the_speakers_hands(tmp_path):
    opts = dict(style="off", house_cut=("dissolve", 0.4), side=6)
    p, _, bad = approved(tmp_path, person(), person(hand=(0.55, 0.70)), FACES, **opts)
    assert not bad and not p.dissolves
    assert "hand" in p.odd["beat:1/join"][1]
    p, _, bad = approved(tmp_path, person(), person(), FACES, **opts)
    assert not bad and [d["frames"] for d in p.dissolves] == [12]


@pytest.mark.parametrize("body", [{}, {1: 0.0}])
def test_moves_off_keeps_a_cut_when_the_hands_cannot_be_checked(body):
    p = plan(make_pieces([3.0, 3.0]), [box()] * 2, style="off", house_cut=("dissolve", 0.4), join_motion=body, join_hands={})
    assert not p.dissolves and "could not be compared" in p.cuts[0]["exempt"]


def test_an_approved_dissolve_nobody_could_look_at_says_so():
    pieces, boxes = make_pieces([3.0] * 3), [box()] * 3
    ask = dict(asked_dissolve={"beat:1/join": 1}, asked_frames=8)
    p = plan(pieces, boxes, join_motion={2: 0.0}, **ask)
    assert p.dissolves == [] and "could not be compared" in p.odd["beat:1/join"][1]
    p = plan(pieces, boxes, join_motion={1: 0.0, 2: 0.0}, join_hands={1: 0.6}, headroom=0.9, **ask)
    assert "a hand" in p.odd["beat:1/join"][1]


@needs_ffmpeg
def test_a_face_that_is_lost_beside_the_cut_is_still_the_speaker(tmp_path):
    """The head turns away for half a second: the blend would show the person twice, whatever the face track says there."""
    lost = seen([(0, 4.0), (4.8, 8)])
    p, plan_ok, _ = approved(tmp_path, person(), person(hand=(0.55, 0.70)), lost)
    assert p.dissolves == [] and p.odd["beat:1/join"][0] == "not_possible" and plan_ok
    blend = {"piece": 1, "f": 24, "frames": 8}
    film(tmp_path / "moving.mp4", waving)
    faces = [s if not 1.9 <= s["t"] < 2.1 else s | {"box": None} for s in FACES]
    assert blend_check({"main": str(tmp_path / "moving.mp4")}, CUT, 30.0, (W, H), [blend], faces)


@needs_ffmpeg
@pytest.mark.parametrize("source", ["screen", "camera"])
def test_the_final_check_knows_which_parts_are_screens(tmp_path, source):
    """The presenter in the corner of two slides is no speaker shot: the slides may change."""
    from pathlib import Path

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.qa import QARun, blended_hands

    film(tmp_path / "a.mp4", waving)
    arts = {
        "work/edl.json": {"fps": 30.0, "out_fps": 30.0, "pieces": CUT},
        "work/ingest.json": {"main": str(tmp_path / "a.mp4"), "width": W, "height": H},
        "work/moves.json": {"dissolves": [{"piece": 1, "f": 24, "frames": 8, "approved": True}]},
        "work/analysis.json": {"rushes": {"main": {"face_engine": "yunet", "faces": FACES}}},
        "work/screen.json": {"decisions": [{"piece": k, "source": source} for k in (0, 1)]},
    }
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=load("talking-head", hardware="cpu"))
    r = QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={}, gates={"moves_soft_pose": True}, _arts=arts)
    blended_hands(r)
    assert r.gates["moves_soft_pose"] is (source == "screen")
