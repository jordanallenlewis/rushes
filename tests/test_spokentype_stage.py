"""The stage that sets spoken words as large type, on a small drawn take: when words come on, where they stand, and what
happens when they have no place."""

from __future__ import annotations

import json
import subprocess

import cv2
import numpy as np
import pysubs2
import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, schema_id, write_artifact
from rushes.bigtype import saved
from rushes.stages import spokentype as st
from rushes.stages.captions import step_aside
from rushes.stages.cut import timeline
from rushes.stages.qa import caption_alignment_errors

FPS = 30.0
SENTENCE = "The new telescope sees ten times further than the last one did."
ONE = [[0.43, 0.2, 0.14, 0.32]]


@pytest.fixture
def run(ctx_factory, monkeypatch):
    """The stage on a grey 4 s take with the given faces: (ctx, work/type.json)."""

    def go(faces=ONE, size=(640, 360), source=(640, 360), cuts=(), edits=None, vf="null", sentence=SENTENCE, **keys):  # noqa: ANN001
        ctx = ctx_factory(
            **{
                "render.width": size[0],
                "render.height": size[1],
                "graphics.type": {"where": "all", **keys},
                "matte.enabled": False,
                "face.engine": "yunet",
            }
        )
        cam = ctx.take / "cam.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=0x8090a0:s={source[0]}x{source[1]}:r=30:d=4.2",
                "-vf",
                vf,
            ]
            + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cam)],
            check=True,
        )
        ctx.w("overlays").mkdir(parents=True, exist_ok=True)
        ends = [0.0, *cuts, 4.0]
        pieces = [{"rush": "main", "src0": a, "src1": b, "sids": []} for a, b in zip(ends, ends[1:])]
        timeline(pieces, FPS)
        text = sentence.split()
        words = [
            {"i": i, "w": w, "t0": 0.5 + 0.22 * i, "t1": 0.7 + 0.22 * i, "asr_t0": 0.5 + 0.22 * i, "asr_t1": 0.7 + 0.22 * i}
            for i, w in enumerate(text)
        ]
        end = words[-1]["t1"]
        edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": str(cam), "pieces": pieces, "runtime": 4.0}
        edl |= {"source_duration": 4.0, "cut_sentences": [], "kept_sentences": [0], "chapters": [], "reject": [], "warnings": []}
        ingest = {"main": str(cam), "duration": 4.2, "width": source[0], "height": source[1], "fps": FPS, "warnings": []}
        ingest |= {"cam": None, "offsets": {}, "broll": {}, "codec": "h264", "rotation": 0, "audio_streams": 0}
        seen = [
            {"t": round(k / 5, 2), "box": faces[0], "n": len(faces), "score": 0.9, "yaw": -0.3, "frontal": True}
            for k in range(21)
            if faces
        ]
        track = {
            "rush": "cam.mp4",
            "offset": 0.0,
            "samples": 21,
            "size": list(source),
            "face_engine": "face/yunet",
            "face_reason": None,
            "face_stats": {"found": 1, "present": 1, "median_box": None},
            "frontal": {"share": 1},
            "activity": [],
            "faces": seen,
            "scenes": [],
        }
        for name, doc in {
            "edl": edl,
            "ingest": ingest,
            "words": words,
            "sentences": [{"id": 0, "w0": 0, "w1": len(text) - 1, "t0": 0.5, "t1": end, "text": sentence}],
            "analysis": {"fps": 5.0, "width": 640, "rushes": {"main": track}},
            "picture": {"layout": "single", "fit": "crop", "width": size[0], "height": size[1]},
        }.items():
            ctx.w(f"{name}.json").write_text(json.dumps({"schema": schema_id(name), **doc} if isinstance(doc, dict) else doc))
            if isinstance(doc, list):
                write_artifact(ctx.w(f"{name}.json"), name, doc)
        if edits:
            (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "type": edits}))
        # the drawn take shows nobody: the face finder answers with the faces of the case
        monkeypatch.setattr(st, "faces_at", lambda _ctx, frames: [(f, tuple(b)) for f, _ in frames for b in faces])
        ctx.stage = "spokentype"
        st.spokentype(ctx)
        return ctx, read_artifact(ctx.w("type.json"), "type")

    return go


def alpha(ctx, f: int, size=(640, 360)) -> np.ndarray:  # noqa: ANN001
    """The brightness of the drawn clip on one of its frames: the ink is white, the shade almost black."""
    clip = overlays.load(ctx)[0]["clip"]
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(ctx.w(clip)), "-vf", f"select=eq(n\\,{f}),format=gray", "-frames:v", "1"]
        + ["-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    )
    return np.frombuffer(r.stdout, np.uint8).reshape(size[1], size[0]).astype(int)


def crosses(a, b) -> bool:  # noqa: ANN001
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def test_off_draws_nothing(run):
    ctx, doc = run(where="off")
    assert doc["groups"] == [] and doc["scenes"] == []
    assert saved.load(ctx) is None and not overlays.load(ctx)


def test_words_come_on_time(run):
    ctx, doc = run()
    words = [w for g in doc["groups"] for w in g["words"]]
    assert " ".join(w["text"] for w in words) == SENTENCE
    assert doc["skipped"] == [] and doc["scenes"][0]["contrast"] >= 4.5
    f0 = doc["scenes"][0]["f0"]
    for g in doc["groups"]:
        assert len([w for w in g["words"] if w["level"] == "big"]) <= 1
        for w in g["words"]:
            assert abs(w["f"] - (0.5 + 0.22 * w["w"]) * FPS) <= 1, w
            x, wide, foot, tall = round(w["x"] * 640), round(w["width"] * 640), round(w["y"] * 360), round(w["size"] * 0.5 * 360)
            part = np.s_[foot - tall : foot, x : x + wide]
            if w["f"] > g["f0"]:
                assert alpha(ctx, w["f"] - 2 - f0)[part].max() < 60, w  # not there before it is said
            read = min(w["f"] + 6, g["f1"] - 2)  # and whole before its block goes
            assert alpha(ctx, read - f0)[part].max() > 170, w


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
def test_the_words_stay_off_the_face_across_cuts(run, size):
    _, doc = run(size=size, cuts=(1.4, 2.6))
    assert doc["groups"] and len(doc["scenes"]) == 1
    for g in doc["groups"]:
        for s in doc["scenes"][0]["shots"]:
            if s["f0"] < g["f1"] and g["f0"] < s["f1"]:
                assert not crosses(g["box"], s["face"]), (g["box"], s["face"])


def test_between_two_people_in_a_wide_shot(run):
    left, right = [0.08, 0.3, 0.07, 0.16], [0.85, 0.3, 0.07, 0.16]
    _, doc = run(faces=[left, right])
    assert doc["groups"]
    for g in doc["groups"]:
        assert 0.35 < g["box"][0] + g["box"][2] / 2 < 0.65
        assert not crosses(g["box"], left) and not crosses(g["box"], right)


def test_no_room_leaves_the_captions(run):
    ctx, doc = run(faces=[[0.05, 0.02, 0.42, 0.9], [0.5, 0.02, 0.45, 0.9]])
    assert doc["groups"] == [] and doc["skipped"] and doc["skipped"][0]["why"]
    assert not overlays.load(ctx)


def test_without_a_face_finder_no_words_beside_several_people(run, monkeypatch):
    real = st.look

    def blind(*a):  # noqa: ANN002
        monkeypatch.setattr(st, "faces_at", lambda *_: None)
        return real(*a)

    monkeypatch.setattr(st, "look", blind)
    _, doc = run(faces=[[0.08, 0.3, 0.07, 0.16], [0.85, 0.3, 0.07, 0.16]])
    assert doc["groups"] == [] and doc["skipped"]


def test_an_edit_changes_one_block(run):
    _, plain = run()
    g = plain["groups"][0]
    _, doc = run(edits=[{"t": g["at"], "place": [0.3, 0.7], "big": -1}])
    first = doc["groups"][0]
    assert abs(first["box"][0] + first["box"][2] / 2 - 0.3) < 0.02 and abs(first["box"][1] + first["box"][3] / 2 - 0.7) < 0.02
    assert all(w["level"] != "big" for w in first["words"])
    _, doc = run(edits=[{"t": g["at"], "off": True}])
    assert g["words"][0]["w"] not in [w["w"] for x in doc["groups"] for w in x["words"]]


def lines(*at) -> pysubs2.SSAFile:  # noqa: ANN002
    subs = pysubs2.SSAFile()
    for a, b, t in at:
        subs.append(pysubs2.SSAEvent(start=a, end=b, text=t, layer=1))
    return subs


def test_the_burned_line_steps_aside_and_comes_back():
    subs = lines((0, 2000, "a"), (2000, 4000, "b"), (4000, 6000, "c"), (6000, 8000, "d"))
    spans, frames = [(0, 4), (5, 9), (10, 12), None], [(0, 60, []), (60, 120, []), (120, 180, []), (180, 240, [])]
    # the second line stands there large as a whole, the third one shares its first word with it
    aside = step_aside(subs, spans, frames, [{"w0": 5, "w1": 10, "f0": 60, "f1": 140}], FPS)
    assert [(e.start, e.end, e.text) for e in subs.events] == [(0, 2000, "a"), (4660, 6000, "c"), (6000, 8000, "d")]
    assert aside == [[1.99, 4.0], [3.99, 4.66]]


def test_a_lit_line_comes_back_with_a_word_and_qa_agrees():
    tag = "{\\1c&H004DD3FF&}"
    said = [(k * 0.5, k * 0.5 + 0.4, f"w{k}") for k in range(8)]
    line = lambda k, a, b: " ".join(tag + w + "{\\r}" if n + a == k else w for n, (_, _, w) in enumerate(said[a:b]))  # noqa: E731
    subs = lines(*[(500 * k, 500 * k + 500, line(k, *((0, 4) if k < 4 else (4, 8)))) for k in range(8)])
    assert caption_alignment_errors(subs, said, "#FFD34D", True) == []
    aside = step_aside(subs, [(0, 3), (4, 7)], [(0, 60, []), (60, 120, [])], [{"w0": 0, "w1": 4, "f0": 0, "f1": 72}], FPS)
    assert [e.start for e in subs.events] == [2500, 3000, 3500]
    assert caption_alignment_errors(subs, said, "#FFD34D", True, aside) == []
    assert caption_alignment_errors(subs, said, "#FFD34D", True) != []


COUNTER = "drawtext=text='0014933':fontcolor=white:fontsize=30:x=250:y=130"  # a camera's own numbers


def word_box(w: dict) -> tuple[float, float, float, float]:
    return w["x"], w["y"] - 0.74 * w["size"], w["width"], 0.79 * w["size"]


def test_words_keep_clear_of_text_in_the_footage(run):
    from rushes.bigtype import check

    ctx, doc = run(faces=(), vf=COUNTER)
    found = st.text_under(ctx, doc)
    assert found and all(crosses(b, (0.4, 0.37, 0.18, 0.05)) for _, b in found)
    assert doc["groups"] and not check.covered(found, doc["groups"])
    # the check sees it when a block is put there by hand
    ctx, doc = run(faces=(), vf=COUNTER, edits=[{"t": 0.5, "place": [0.5, 0.4]}])
    assert check.covered(st.text_under(ctx, doc), doc["groups"])


def shade(ctx, f: int, size=(640, 360)) -> np.ndarray:  # noqa: ANN001
    """How dark the drawn clip makes each pixel on one of its frames (its alpha), without the grain."""
    clip = ctx.w(overlays.load(ctx)[0]["clip"])
    cmd = ["ffmpeg", "-v", "error", "-i", str(clip), "-vf", f"select=eq(n\\,{f}),alphaextract,format=gray", "-frames:v", "1"]
    raw = subprocess.run([*cmd, "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    return cv2.GaussianBlur(np.frombuffer(raw, np.uint8).reshape(size[1], size[0]).astype(np.float32), (0, 0), 2)


@pytest.mark.parametrize("x, y", [(250, 130), (430, 60), (500, 290)])
def test_the_shade_runs_evenly_over_text_in_the_footage(run, x, y):
    """A camera's own number keeps no light of its own: no bright patch round it in the dark (#1047)."""
    vf = f"drawtext=text='933':fontcolor=white:fontsize=30:x={x}:y={y}"
    ctx, doc = run(faces=(), vf=vf)
    g, sc = doc["groups"][0], doc["scenes"][0]
    dark = shade(ctx, g["f0"] - sc["f0"] - 1)  # the shade is there, the first word is not
    assert dark.max() > 60
    area = dark[max(0, y - 50) : y + 80, max(0, x - 60) : x + 120]
    # the lightest spot of the area lies on its rim, and the darkness bends nowhere faster than the slope of the wash
    rim = min(area[0].min(), area[-1].min(), area[:, 0].min(), area[:, -1].min())
    assert area[8:-8, 8:-8].min() >= rim - 1
    for line in (area[area.shape[0] // 2], dark[y + 12]):
        steps = np.diff(line[::12])
        assert (steps >= -1).all() or (steps <= 1).all(), steps  # one way only


def test_the_shade_keeps_its_depth_where_the_picture_goes_on():
    """A pause cut out of a still shot: no step in the light there; a new picture may have its own depth."""
    dim, bright = np.full((36, 64), 40, np.uint8), np.full((36, 64), 235, np.uint8)
    lit = dim.copy()
    lit[14:20, 40:60] = 150  # something light in it is no new picture
    grey = np.stack([dim] * 30 + [lit] * 30 + [bright] * 30)
    sc = st.Scene(0, 90, [], shots=[st.Shot(a, a + 30, 0, None, 0, None, 0, st.P.WHOLE) for a in (0, 30, 60)])
    maps = st.Maps(np.zeros_like(grey), grey, [False] * 90, np.zeros_like(grey))
    assert [[s.f0 for s in run] for run in st.same_picture(sc, maps)] == [[0, 30], [60]]


def test_the_light_comes_back_in_a_long_pause_and_never_pumps():
    fps = 30.0
    rows = [{"f0": 60, "f1": 120}, {"f0": 145, "f1": 200}, {"f0": 320, "f1": 380}]
    sc = st.Scene(0, 500, [])
    deep = np.array([st.depth_at(sc, rows, f, fps) for f in range(500)])
    for r in rows:
        assert (deep[r["f0"] : r["f1"]] == 1).all()  # all of it behind the words
    assert (deep[120:145] == 1).all()  # a short pause: nothing moves
    assert deep[250:270].min() < 0.05 and deep[0] < 0.05 and deep[-1] < 0.05
    assert np.abs(np.diff(deep)).max() < 0.07  # slowly, both ways
    near = [{"f0": 0, "f1": 60}, {"f0": 60 + 38, "f1": 150}]  # just over the shortest pause: it hardly moves
    assert min(st.depth_at(st.Scene(0, 150, []), near, f, fps) for f in range(150)) > 0.9


def test_the_room_stays_visible_in_the_shade(run):
    _, doc = run()
    assert doc["scenes"][0]["dark"] < 0.9 and doc["scenes"][0]["contrast"] >= st.CONTRAST


def test_upright_the_border_of_the_picture_never_shows(run):
    """Above the picture there is nothing: whatever the light does, its edge is all dark."""
    ctx, doc = run(faces=[[0.3, 0.22, 0.36, 0.2]], size=(360, 640), source=(360, 640))
    x, y, k = doc["scenes"][0]["shots"][0]["view"]
    assert y < 0
    opaque = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(ctx.w(overlays.load(ctx)[0]["clip"])), "-vf", "alphaextract", "-frames:v", "1"]
        + ["-pix_fmt", "gray", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    )
    a = np.frombuffer(opaque.stdout, np.uint8).reshape(640, 360)
    assert a[: int(-y * k * 640) + 2].min() >= 253


@pytest.mark.parametrize("fade, hidden", [(0, 18), (0.1, 11)])
def test_cut_out_frames_exclude_only_opaque_broll(run, monkeypatch, fade, hidden):
    def person(_self, f0, f1):
        mask = np.zeros((360, 640), np.float32)
        mask[:, 280:360] = 1
        yield from (mask for _ in range(f0, f1))

    def insert(ctx):
        return [{"clip": str(ctx.take / "cam.mp4"), "f0": 24, "f1": 42, "fade": fade}]

    monkeypatch.setattr(st.Under, "alphas", person)
    monkeypatch.setattr(st, "_broll", insert)
    monkeypatch.setattr(st, "_faces_in", lambda *_: [])
    _, doc = run(cuts=(3.0,), sentence="The new telescope sees ten times further than before.")
    (scene,) = doc["scenes"]
    assert scene["f1"] - scene["f0"] == 90
    assert scene["cut_out_frames"] == 90 - hidden
    assert not scene["cut_out"]


def test_a_hand_that_leaves_the_picture_goes_into_the_dark(run, monkeypatch):
    """The recording ends beside the words: an arm reaching out of it is not cut off upright."""

    def person(_self, f0, f1):  # noqa: ANN001, ANN202
        m = np.zeros((360, 640), np.float32)
        m[:, 300:460], m[300:340, :] = 1, 1  # the speaker, and an arm across the whole picture
        yield from (m for _ in range(f0, f1))

    monkeypatch.setattr(st.Under, "alphas", person)
    ctx, doc = run(faces=[[0.42, 0.15, 0.14, 0.3]])
    scene = doc["scenes"][0]
    assert scene["cut_out"] and scene["cut_out_frames"] == scene["f1"] - scene["f0"]
    shot = scene["shots"][0]
    x, y, k = shot["view"]
    past = -x if x < 0 else x + 1 / k - 1
    assert past > 0.01  # the speaker was moved aside, so the frame reaches past the picture
    clip = ctx.w(overlays.load(ctx)[0]["clip"])
    cmd = ["ffmpeg", "-v", "error", "-i", str(clip), "-vf", "alphaextract,format=gray,select=eq(n\\,45)", "-frames:v", "1"]
    got = subprocess.run([*cmd, "-f", "rawvideo", "-"], check=True, capture_output=True)
    a = np.frombuffer(got.stdout, np.uint8).reshape(360, 640).astype(int)
    arm = a[round((320 / 360 - y) * k * 360)]
    arm = arm if x < 0 else arm[::-1]
    edge = round(past * k * 640)
    assert arm[: edge + 2].min() >= 250
    assert np.abs(np.diff(arm[: edge + 120])).max() <= 14  # and it fades: no step


def test_without_a_cut_out_words_keep_off_an_arm_that_is_held_still(run, monkeypatch):
    _, before = run()
    x, y, w, h = before["groups"][0]["box"]
    view = before["scenes"][0]["shots"][0]["view"]

    def seen(_ctx, _under, sc):  # noqa: ANN001, ANN202
        m = np.zeros((180, 320), np.float32)
        at = [(x / view[2] + view[0]) * 320, ((x + w) / view[2] + view[0]) * 320]
        rows = [(y / view[2] + view[1]) * 180, ((y + 0.6 * h) / view[2] + view[1]) * 180]
        m[int(rows[0]) : int(rows[1]), max(0, int(at[0])) : int(at[1])] = 1
        return [m] * (sc.f1 - sc.f0)

    monkeypatch.setattr(st, "quick_people", seen)
    _, doc = run()
    assert doc["scenes"][0]["cut_out_frames"] == 0
    arm = (x, y, w, 0.6 * h)
    assert doc["groups"] and not any(crosses(g["box"], arm) for g in doc["groups"])


@pytest.mark.e2e
def test_the_finished_video_shows_the_words_and_keeps_the_caption_file(sample_run):
    """The sample take has no people in it: the words stand over the footage, measured on the finished file."""
    from rushes.pipeline import Ctx, run
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    before = (sample_run.out / "out" / "captions.srt").read_text(encoding="utf-8")
    prof = load("talking-head", hardware="cpu", overrides=[*SAMPLE_SET, "graphics.type.where=all"])
    ctx = Ctx(take=sample_run.take, outdir=sample_run.out, profile=prof)
    assert run(ctx)
    qa = json.loads(ctx.o("qa.json").read_text(encoding="utf-8"))
    assert qa["gates"]["large_type"] and qa["gates"]["caption_alignment"], qa["info"]["large_type"]
    assert ctx.o("captions.srt").read_text(encoding="utf-8") == before
    burned = pysubs2.load(str(ctx.w("captions.ass")))
    for g in read_artifact(ctx.w("type.json"), "type")["groups"]:
        middle = (g["f0"] + g["f1"]) / 2 / FPS * 1000
        assert not [e for e in burned if e.start <= middle < e.end], g["id"]


@pytest.mark.parametrize("a, b", [(0.0, 4.0), (1.6, 2.4)])
def test_a_drawn_scene_has_the_picture_to_itself(run, a, b):
    """It fills the frame, so the words would vanish under it while the captions stepped aside: the captions say them."""
    ctx, doc = run()
    assert doc["groups"]
    clip = ctx.w("scenes/scene-00.mkv")
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"x")
    ctx.stage = "scenes"
    overlays.register(ctx, "scene-00", "drawn-scene", a, b, (0.0, 0.0, 1.0, 1.0), clip, 40, layer="base", reason="by hand")
    ctx.stage = "spokentype"
    assert ctx.w("overlays/scenes.json") in st._inputs(ctx)  # another drawing: the step runs again
    st.spokentype(ctx)
    doc = read_artifact(ctx.w("type.json"), "type")
    assert not doc["groups"] and doc["skipped"][0]["why"] == "a drawn scene fills the frame"
    assert [o["owner"] for o in overlays.load(ctx)] == ["scenes"]
    assert saved.load(ctx) is None  # so no caption steps aside
