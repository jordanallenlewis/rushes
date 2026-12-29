"""The stage that sets spoken words as large type, on a small drawn take: when words come on, where they stand, and what
happens when they have no place."""

from __future__ import annotations

import json
import re
import subprocess
from types import SimpleNamespace

import cv2
import numpy as np
import pysubs2
import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, schema_id, write_artifact
from rushes.bigtype import saved
from rushes.render.camera import Seg
from rushes.stages import spokentype as st
from rushes.stages.captions import step_aside
from rushes.stages.cut import timeline
from rushes.stages.qa import caption_alignment_errors

FPS = 30.0
SENTENCE = "The new telescope sees ten times further than the last one did."
ONE = [[0.43, 0.2, 0.14, 0.32]]


@pytest.fixture
def run(ctx_factory, monkeypatch, session_clip):
    """The stage on a grey 4 s take with the given faces: (ctx, work/type.json)."""

    def go(faces=ONE, size=(640, 360), source=(640, 360), cuts=(), edits=None, vf="null", style=None, **keys):  # noqa: ANN001
        ctx = ctx_factory(
            **{
                "render.width": size[0],
                "render.height": size[1],
                "graphics.type": {"where": "all", **keys, **(style or {})},
                "matte.enabled": False,
                "face.engine": "yunet",
            }
        )
        cam = ctx.take / "cam.mp4"
        src = f"color=0x8090a0:s={source[0]}x{source[1]}:r=30:d=4.2"
        session_clip(cam, "-f", "lavfi", "-i", src, "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
        ctx.w("overlays").mkdir(parents=True, exist_ok=True)
        ends = [0.0, *cuts, 4.0]
        pieces = [{"rush": "main", "src0": a, "src1": b, "sids": []} for a, b in zip(ends, ends[1:])]
        timeline(pieces, FPS)
        text = SENTENCE.split()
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
            "transcribe": {"engine": "faster-whisper", "language": "en", "confirmed": "en"},
            "words": words,
            "sentences": [{"id": 0, "w0": 0, "w1": len(text) - 1, "t0": 0.5, "t1": end, "text": SENTENCE}],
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


def test_the_grey_clip_is_private(tmp_path, session_clip, monkeypatch):
    from . import conftest

    def encode(dst, *args):
        assert args == ("fixed",)
        dst.write_bytes(b"original")

    monkeypatch.setattr(conftest, "atomic_ffmpeg", encode)
    first = session_clip(tmp_path / "first.mp4", "fixed")
    first.write_bytes(b"changed")
    monkeypatch.setattr(conftest, "atomic_ffmpeg", lambda *a: pytest.fail("encoded twice"))
    assert session_clip(tmp_path / "second.mp4", "fixed").read_bytes() == b"original"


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


def test_a_hand_that_leaves_the_picture_goes_into_the_dark(run, monkeypatch):
    """The recording ends beside the words: an arm reaching out of it is not cut off upright."""

    def person(_self, f0, f1):  # noqa: ANN001, ANN202
        m = np.zeros((360, 640), np.float32)
        m[:, 300:460], m[300:340, :] = 1, 1  # the speaker, and an arm across the whole picture
        yield from (m for _ in range(f0, f1))

    monkeypatch.setattr(st.Under, "alphas", person)
    ctx, doc = run(faces=[[0.42, 0.15, 0.14, 0.3]])
    shot = doc["scenes"][0]["shots"][0]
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


def test_review_says_when_a_card_leaves_no_room_for_edited_words(run, monkeypatch):
    seen = []
    monkeypatch.setattr(st, "log", seen.append)
    monkeypatch.setattr(st, "_blocked", lambda *_: [(0, 120, "a card is on screen")])
    text = "The train leaves at one."
    _, doc = run(edits=[{"t": 0.5, "words": 5, "text": text}])
    item = doc["skipped"][0]
    assert " ".join(w[3] for w in item["caption"]) == text
    assert item["why"] in seen and "captions" in item["why"]


def person(sc, boxes):  # noqa: ANN001, ANN201
    m = np.zeros((180, 320), np.float32)
    for x, y, w, h in boxes:
        m[max(0, int(y * 180)) : int((y + h) * 180), max(0, int(x * 320)) : int((x + w) * 320)] = 1
    return [m] * (sc.f1 - sc.f0)


def test_somebody_whose_face_is_not_found_is_kept_clear(run, monkeypatch):
    """The face finder missed a small face: the person is in the way all the same (#1047)."""
    body = (0.36, 0.2, 0.28, 0.8)
    _, blind = run(faces=())
    assert any(crosses(g["box"], body) for g in blind["groups"])  # where the words like to be
    monkeypatch.setattr(st, "quick_people", lambda _ctx, _under, sc: person(sc, [body]))
    _, doc = run(faces=())
    assert doc["groups"] and not any(crosses(g["box"], body) for g in doc["groups"])


def test_somebody_in_the_footage_is_kept_clear(run, monkeypatch):
    """A person in B-roll, hands and all, not only a face."""
    body = (0.36, 0.1, 0.28, 0.9)
    _, plain = run(faces=())
    assert any(crosses(g["box"], body) for g in plain["groups"])

    def spans(ctx):  # noqa: ANN001, ANN202
        return [{"clip": str(ctx.take / "cam.mp4"), "f0": 0, "f1": 120}]

    def cut(_ctx, _under, sc):  # noqa: ANN001, ANN202
        return ((sc.f0 + k, m) for k, m in enumerate(person(sc, [body])))

    monkeypatch.setattr(st, "_broll", spans)
    monkeypatch.setattr(st, "broll_faces", lambda *_: [])
    monkeypatch.setattr(st.Under, "covered", lambda _self, _f: 1.0)
    monkeypatch.setattr(st, "quick_footage", cut)
    _, doc = run(faces=())
    assert doc["groups"] and not any(crosses(g["box"], body) for g in doc["groups"])


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
def test_the_words_take_the_gap_between_two_people(run, monkeypatch, size):
    """Not over one's shoulder, where there is more room (#1047)."""
    left, right = (0.02, 0.35, 0.2, 0.65), (0.56, 0.3, 0.24, 0.7)
    monkeypatch.setattr(st, "quick_people", lambda _ctx, _under, sc: person(sc, [left, right]))
    _, doc = run(faces=[[0.6, 0.32, 0.12, 0.2], [0.08, 0.37, 0.1, 0.18]], size=size, source=size)
    assert doc["groups"]
    for g in doc["groups"]:
        x, _, w, _ = g["box"]
        assert 0.22 <= x and x + w <= 0.56, g["box"]


def test_a_closer_look_finds_a_small_face_and_a_second_one(run, monkeypatch):
    """The first look saw one small face or none: enlarged there are two, on somebody's cut-out and on more than one look."""
    ctx, _ = run(faces=())
    faces = [(0.2, 0.3, 0.06, 0.12), (0.7, 0.3, 0.05, 0.1), (0.45, 0.8, 0.05, 0.1)]  # the last one is on nobody
    under = SimpleNamespace(src=(640, 360), fps=FPS, segs=[], fit=st.Fit(0, 1, 0, 1), covered=lambda _f: 0.0)
    under.colours = lambda a, b, size: ((f, np.zeros((size[1], size[0], 3), np.uint8)) for f in range(a, b))
    shot = st.Shot(0, 120, 0, None, 0, None)
    monkeypatch.setattr(
        st, "cut_frames", lambda *_: person(SimpleNamespace(f0=0, f1=4), [(0.1, 0.2, 0.25, 0.8), (0.6, 0.2, 0.25, 0.8)])
    )

    def found(_ctx, tiles):  # noqa: ANN001, ANN202
        out = []
        for n, _ in tiles:
            x, y = (n % 9) % 3 / 4, (n % 9) // 3 / 4  # the window's corner
            out += [
                (n, (2 * (a - x), 2 * (b - y), 2 * w, 2 * h)) for a, b, w, h in faces if x <= a <= x + 0.4 and y <= b <= y + 0.4
            ]
        return out

    monkeypatch.setattr(st, "faces_at", found)
    said = [st.Said(0, [], 10, 60)]
    st.look_closer(ctx, under, [shot], said)
    assert shot.faces == 2 and shot.face == pytest.approx(faces[0], abs=0.01)
    late = st.Shot(300, 400, 0, None, 0, None)
    st.look_closer(ctx, under, [late], said)
    assert late.faces == 0  # nobody speaks large there: no look


def test_a_block_the_final_check_refused_goes_to_the_captions(run):
    ctx, doc = run()
    first = doc["groups"][0]
    ctx.w("qa-heal.json").write_text(
        json.dumps({"type": [{k: first[k] for k in ("w0", "w1", "f0", "f1", "box")} | {"fault": "hand"}]})
    )
    assert ctx.w("qa-heal.json") in st._inputs(ctx)
    st.spokentype(ctx)
    after = read_artifact(ctx.w("type.json"), "type")
    assert not after["groups"] and after["skipped"][0]["why"] == st.REFUSED["hand"]  # the whole sentence, never half of it
    other = {**{k: first[k] for k in ("w0", "w1", "f0", "f1", "box")}, "fault": "hand", "over": ["another.mkv"]}
    ctx.w("qa-heal.json").write_text(json.dumps({"type": [other]}))  # it was at fault over other footage
    st.spokentype(ctx)
    assert read_artifact(ctx.w("type.json"), "type")["groups"] == doc["groups"]
    ctx.w("qa-heal.json").write_text(json.dumps({"type": [{**other, "over": [], "look": "other settings"}]}))
    st.spokentype(ctx)
    assert read_artifact(ctx.w("type.json"), "type")["groups"] == doc["groups"]
    far = {**first, "box": [0.9, 0.9, 0.05, 0.05]}  # another place was at fault: this one is tried
    ctx.w("qa-heal.json").write_text(json.dumps({"type": [{k: far[k] for k in ("w0", "w1", "f0", "f1", "box")}]}))
    st.spokentype(ctx)
    assert read_artifact(ctx.w("type.json"), "type")["groups"] == doc["groups"]


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
def test_a_camera_move_and_a_cut_inside_the_sentence(run, monkeypatch, size):
    """A push-in carries somebody into the place the words would have: they keep off on every frame, across the cut too."""
    body = (0.74, 0.1, 0.24, 0.9)
    monkeypatch.setattr(st, "quick_people", lambda _ctx, _under, sc: person(sc, [body]))
    segs = [Seg(20, 119, 1.0, 2.0, (0.75, 0.5), (0.75, 0.5))]

    def met(doc):  # noqa: ANN001, ANN202
        for g in doc["groups"]:
            for f in range(g["f0"], g["f1"]):
                if (b := st.moved_box(body, segs, f)) and crosses(g["box"], b):
                    yield f

    _, still = run(faces=(), size=size, source=size, cuts=(1.6,))
    assert list(met(still))  # without a look at the move they would collide
    monkeypatch.setattr(st, "load_segments", lambda _ctx: segs)
    _, doc = run(faces=(), size=size, source=size, cuts=(1.6,))
    assert doc["groups"] and not list(met(doc))


def test_nobody_there_the_words_take_the_calmest_side(run):
    """One half of the picture is a restless pattern, the other plain."""
    for left, side in ((True, 1), (False, -1)):
        half = "lt(X,320)" if left else "gte(X,320)"
        vf = f"geq=lum='if({half},255*mod(floor(X/9)+floor(Y/9)+N,2),90)':cb=128:cr=128"
        _, doc = run(faces=(), vf=vf)
        assert doc["groups"]
        for g in doc["groups"]:
            assert (g["box"][0] + g["box"][2] / 2 - 0.5) * side > 0.05, (left, g["box"])


def test_key_takes_the_most_telling_third(run, monkeypatch):
    ctx, _ = run(where="key")
    rows = [st.Said(k, [st.W.Word(5 * k + n, k + n / 10, k + n / 10 + 0.08, w) for n, w in enumerate("this is sentence number one".split())], 30 * k)
            for k in range(9)]  # fmt: skip
    monkeypatch.setattr(st, "spoken", lambda _ctx: rows)
    score = {k: (0.9 if k in (2, 5, 7) else 0.4) for k in range(9)}
    ctx.w("salience.json").write_text("{}")
    real = st.read_artifact
    rows_ = {"sentences": [{"id": k, "score": v} for k, v in score.items()]}
    monkeypatch.setattr(st, "read_artifact", lambda p, name: rows_ if name == "salience" else real(p, name))
    assert [s.sid for s in st.chosen(ctx)] == [2, 5, 7]


@pytest.mark.parametrize(
    ("key", "value", "holds"),
    [
        ("size", 0.8, lambda a, b: b["groups"][0]["words"][0]["size"] < 0.95 * a["groups"][0]["words"][0]["size"]),
        ("colour", "#ffe27a", lambda a, b: (a["ink"], b["ink"]) == ("#f7f5f0", "#ffe27a")),
        ("fonts", "poster", lambda a, b: b["fonts"]["big"] == "Anton-Regular.ttf" != a["fonts"]["big"]),
        ("side", "right", lambda a, b: a["scenes"][0]["shots"][0]["side"] == "left" and b["scenes"][0]["shots"][0]["side"] == "right"),
        ("dark", 0.95, lambda a, b: a["scenes"][0]["dark"] < 0.9 <= b["scenes"][0]["dark"]),
        ("max_zoom", 1.0, lambda a, b: b["scenes"][0]["shots"][0]["view"][2] == 1.0 < a["scenes"][0]["shots"][0]["view"][2]),
        ("entrance", "line", lambda a, b: all(len({w["f"] for w in g["words"]}) == 1 for g in b["groups"]) and len({w["f"] for w in a["groups"][0]["words"]}) > 1),
    ],
)  # fmt: skip
def test_every_style_setting_reaches_the_picture(run, key, value, holds):
    faces = [[0.43, 0.2, 0.12, 0.24]]
    _, usual = run(faces=faces)
    _, styled = run(faces=faces, style={key: value})
    assert holds(usual, styled), (key, styled["scenes"][0], styled["groups"][0])


def test_a_block_with_no_room_to_come_later_says_so(run, monkeypatch):
    """The next block is said right after it: words come within two frames of being said, so there is no time to give."""
    told = []
    monkeypatch.setattr(st, "log", told.append)
    _, plain = run()
    one = plain["groups"][0]
    _, doc = run(edits=[{"t": one["at"], "shift": 0.5}])
    assert abs(doc["groups"][0]["f0"] - one["f0"]) <= 2 and any("moves by" in t and "0.5" in t for t in told)


@pytest.mark.parametrize("by", [-0.2, 0.2])
def test_a_block_moves_in_time_as_a_whole(run, by):
    _, plain = run()
    one = plain["groups"][0 if by < 0 else -1]
    _, doc = run(edits=[{"t": one["at"], "shift": by}])
    moved = next(g for g in doc["groups"] if g["w0"] == one["w0"])
    assert [w["f"] for w in moved["words"]] == [w["f"] + round(by * FPS) for w in one["words"]]
    assert all(a["f1"] <= b["f0"] for a, b in zip(doc["groups"], doc["groups"][1:]))


def test_a_block_is_never_moved_so_far_that_it_flashes(run):
    _, plain = run()
    _, doc = run(edits=[{"t": plain["groups"][-1]["at"], "shift": 4}, {"t": plain["groups"][0]["at"], "text": "  "}])
    assert [w["w"] for g in doc["groups"] for w in g["words"]] == list(range(len(SENTENCE.split())))
    assert not any(st.brief(g, FPS) for g in doc["groups"])


def test_the_shade_follows_the_cut_out(run, monkeypatch):
    """Beside the hair it is dark, on the hair hardly."""

    def cut(_self, f0, f1):  # noqa: ANN001, ANN202
        m = np.zeros((360, 640), np.float32)
        m[60:, 250:420] = 1
        yield from (m for _ in range(f0, f1))

    monkeypatch.setattr(st.Under, "alphas", cut)
    ctx, doc = run(faces=[[0.43, 0.2, 0.14, 0.32]])
    sc = doc["scenes"][0]
    x, y, k = sc["shots"][0]["view"]
    a = shade(ctx, doc["groups"][0]["f0"] - sc["f0"])
    row = a[round((100 / 360 - y) * k * 360)]
    at = lambda px: row[round((px / 640 - x) * k * 640)]  # noqa: E731
    assert at(238) > 60 and at(262) < 0.5 * at(238)


def finished(ctx, doc):  # noqa: ANN001, ANN201
    """The drawn clip over the take, as a master, and the final check's view of it."""
    from rushes.stages.qa import QARun

    clip, out = ctx.w(overlays.load(ctx)[0]["clip"]), ctx.o("master.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    f0 = doc["scenes"][0]["f0"]
    graph = f"[0:v]scale=640:360[a];[1:v]setpts=PTS+{f0 / FPS}/TB[b];[a][b]overlay=eof_action=pass"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(ctx.take / "cam.mp4"), "-i", str(clip), "-filter_complex", graph]
    subprocess.run([*cmd, "-frames:v", "120", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(out)], check=True)
    r = QARun(ctx, {}, out, {})
    r._arts["out/master.json"] = {}
    return r


def test_the_final_check_fails_on_a_face_a_hand_and_faint_words(run, monkeypatch):
    """The gate itself, on a finished file: what is found under a word fails it, and is named for the repair."""
    from rushes.engines import matte_mediapipe
    from rushes.stages.qa import large_type_family

    ctx, doc = run()
    g = doc["groups"][-1]
    x, y, w, h = g["box"]
    clear = np.zeros((360, 640), bool)
    under = clear.copy()
    under[int((y + h / 2) * 360) : int((y + h) * 360), int(x * 640) : int((x + w) * 640)] = True

    def check(faces=(), hands=clear, skin=clear, frames=range(400)):  # noqa: ANN001, ANN202
        r = finished(ctx, doc)
        monkeypatch.setattr(st, "faces_at", lambda _ctx, kept: [(f, b) for f, _ in kept for b in faces])
        n = iter(range(10**6))
        monkeypatch.setattr(
            matte_mediapipe,
            "skin",
            lambda rows, _workers=1: [(hands, skin) if next(n) in frames else (clear, clear) for _ in rows],
        )
        large_type_family(r)
        return r.gates["large_type"], r.info["large_type"]

    good, info = check()
    assert good and info["refused"] == [] and info["words"] == len(SENTENCE.split())  # every word is measured
    assert info["looked_at"] < info["frames"] and info["lowest"]["contrast"] >= 4.5
    for more, fault in (({"faces": [(x, y, w, h)]}, "face"), ({"hands": under}, "hand"), ({"skin": under}, "face")):
        good, info = check(**more)
        assert not good and {k["fault"] for k in info["refused"]} == {fault}, (fault, info)
        assert g["w0"] in [k["w0"] for k in info["refused"]]
    monkeypatch.setattr(st, "text_under", lambda *_: [(g["f0"] + 4, (x, y, w, h))])
    good, info = check()
    assert not good and info["over_text"] and {k["fault"] for k in info["refused"]} == {"text"}
    monkeypatch.setattr(st, "text_under", lambda *_: [])
    from rushes.bigtype import check as measure

    with monkeypatch.context() as m:
        m.setattr(measure, "PHONE_PX", 500.0)  # as if the words were far too small
        good, info = check()
        assert not good and {k["fault"] for k in info["refused"]} == {"small"}
    late = info["looked_at"] - 3  # a hand on one single frame
    good, info = check(hands=under, frames=[late])
    assert not good and [k["w0"] for k in info["refused"]] == [g["w0"]]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=0xe0e0e0:s=640x360:r=30:d=4.2", str(ctx.take / "cam.mp4")],
        check=True,
    )
    r = finished(ctx, doc)
    monkeypatch.setattr(st, "text_under", lambda *_: [])
    large_type_family(r)
    assert not r.gates["large_type"] and {k["fault"] for k in r.info["large_type"]["refused"]} == {"faint"}


def test_the_cut_out_may_be_made_for_the_large_words(run):
    """The matte step names who uses each piece: with a real cut-out the large words read that file (#1047)."""
    ctx, _ = run()
    piece = st.from_dicts(read_artifact(ctx.w("edl.json"), "edl")["pieces"], FPS)[0]
    (row,) = st.matte_ranges(ctx, [(piece, 0, 0)])
    text = (st.D.FONTS.parent / "schema" / "artifacts" / "matte.json").read_text(encoding="utf-8")
    known = re.search(r'"consumers": \{.*?"enum": \[(.*?)\]', text, re.S)
    assert f'"{row["consumer"]}"' in known.group(1)


def test_a_word_said_right_before_a_cut_is_still_read(run, monkeypatch):
    """The picture cuts to somebody on the other side just after a word: its block stays a moment, the sentence whole."""
    real = st.frame_shots

    def other_side(shots, *a, **k):  # noqa: ANN001, ANN002, ANN003
        real(shots, *a, **k)
        shots[-1].side = -shots[0].side
        shots[-1].view = st.P.frame_for(ONE[0], shots[-1].side, False, 16 / 9)

    monkeypatch.setattr(st, "frame_shots", other_side)
    _, doc = run(cuts=(1.42,))  # "ten" is said at 1.38 s
    assert [w["w"] for g in doc["groups"] for w in g["words"]] == list(range(len(SENTENCE.split()))), doc["skipped"]
    assert not any(st.brief(g, FPS) for g in doc["groups"])
    for g in doc["groups"]:
        assert all(abs(w["f"] - (0.5 + 0.22 * w["w"]) * FPS) <= 2 for w in g["words"])


def test_somebody_who_is_there_for_one_frame_is_found(run, monkeypatch):
    """Between two of the regular looks a hand crosses the words, on a single frame of the finished video."""
    from rushes.engines import matte_mediapipe
    from rushes.stages.qa import large_type_family

    ctx, doc = run()
    g = doc["groups"][-1]
    x, y, w, h = (v * k for v, k in zip(g["box"], (640, 360, 640, 360)))
    at = next(f for f in range(g["f1"] - 12, g["f1"]) if f % 5 == 2)  # looked at regularly: every fifth
    r = finished(ctx, doc)
    marked = r.master.with_name("marked.mp4")
    draw = f"drawbox=x={x:.0f}:y={y:.0f}:w={w:.0f}:h={h:.0f}:color=0x605040:t=fill:enable='eq(n,{at})'"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(r.master),
            "-vf",
            draw,
            "-c:v",
            "libx264",
            "-crf",
            "8",
            "-pix_fmt",
            "yuv420p",
            str(marked),
        ],
        check=True,
    )
    r.master = marked
    monkeypatch.setattr(st, "faces_at", lambda *_: [])
    row, col = int(y + h / 2), int(x + w / 2)

    def skin(rows, _workers=1):  # noqa: ANN001, ANN202
        for rgb in rows:
            k = rgb.shape[1] / 640
            tone = rgb[int(row * k), int(col * k)].astype(int)
            yield np.full((360, 640), abs(tone - (0x60, 0x50, 0x40)).max() < 14), np.zeros((360, 640), bool)

    monkeypatch.setattr(matte_mediapipe, "skin", lambda rows, workers=1: list(skin(rows)))
    large_type_family(r)
    assert not r.gates["large_type"] and {q["frame"] for q in r.info["large_type"]["over_hands"]} == {at}


def test_the_cutter_gets_dark_and_snowy_pictures_so_that_it_sees_people():
    rng = np.random.default_rng(3)
    dark = np.full((360, 640, 3), 24, np.uint8)
    dark[100:, 250:390] = 40  # somebody in dark clothes
    snow = dark.copy()
    snow[rng.random((360, 640)) < 0.04] = 230
    clean, seen = st.for_the_cutter(dark), st.for_the_cutter(snow)
    assert clean.shape == (st.LOOK_W, st.LOOK_W, 3) and np.abs(seen.astype(int) - clean).max() < 60 and clean.mean() > 70
    y, x, h, w = st._inside_the_square((640, 360))
    assert w == st.LOOK_W and w / h == pytest.approx(16 / 9, abs=0.02)  # its shape stays
    person, beside = seen[y + h - 20, x + w // 2].mean(), seen[y + h - 20, x + 20].mean()
    assert person > beside + 10
    light = np.full((360, 640, 3), 140, np.uint8)
    assert (st.lifted(light) == light).all()


def test_the_masks_come_back_in_the_shape_of_the_picture(run, monkeypatch):
    ctx, _ = run()
    for size in ((640, 360), (360, 640)):
        y, x, h, w = st._inside_the_square(size)
        mask = np.zeros((st.LOOK_W, st.LOOK_W), np.float32)
        mask[y : y + h, x : x + w // 2] = 1  # somebody on the left half
        monkeypatch.setattr(st, "quick_cut", lambda *_: "there")
        monkeypatch.setattr(st, "read_alpha", lambda _p, mask=mask: iter([mask] * 3))
        got = st.cut_frames(ctx, (np.zeros((size[1], size[0], 3), np.uint8) for _ in range(3)), 3, size, FPS)
        assert len(got) == 3 and got[0].shape[1] == 320
        assert got[0][:, :150].min() == 255 and got[0][:, 170:].max() == 0


def test_a_word_too_brief_to_read_leaves_its_sentence_to_the_captions():
    words = [{"f": 10}, {"f": 20}]
    assert st.brief({"f1": 23, "words": words}, 30.0) and not st.brief({"f1": 25, "words": words}, 30.0)


def test_the_smallest_words_can_be_read_on_a_phone():
    from rushes.bigtype import check

    for tall, (w, h) in {False: (1920, 1080), True: (1080, 1920)}.items():
        px = st.SMALLEST[tall] * (w if tall else h) * min(st.W.SIZES.values()) * 360 / w
        assert px >= check.PHONE_PX, (tall, px)
    assert check.PHONE_PX >= 10


def test_a_passer_by_in_the_shade_leaves_the_dark_side_free(run, monkeypatch):
    """Somebody far behind the speaker is not seen in the shade; an arm of the speaker is in the way there too."""
    _, usual = run()
    x, y, w, h = usual["groups"][0]["box"]
    vx, vy, k = usual["scenes"][0]["shots"][0]["view"]
    body, far = (0.4, 0.15, 0.2, 0.85), ((x / k + vx), (y / k + vy), 0.3 * w / k, 0.9 * h / k)
    monkeypatch.setattr(st, "quick_people", lambda _ctx, _under, sc: person(sc, [body, far]))
    _, doc = run()
    assert doc["groups"][0]["box"] == pytest.approx(usual["groups"][0]["box"], abs=0.03)
    arm = (max(0.0, far[0]), far[1], 0.45 - max(0.0, far[0]), far[3])
    monkeypatch.setattr(st, "quick_people", lambda _ctx, _under, sc: person(sc, [body, arm]))
    _, doc = run()
    shown = st.P.View(vx, vy, k).box(arm)
    assert doc["groups"] and not any(crosses(g["box"], shown) for g in doc["groups"])


def test_close_sentences_never_share_a_frame():
    for fps in (24, 25, 30, 50, 60):
        for gap in (0.10, 0.12, 0.14, 0.16):
            starts = [0.5, 0.8, 1.1, 1.4, 1.4 + gap, 1.8, 2.1, 2.4]
            ws = [st.W.Word(i, t, t + 0.2, w) for i, (t, w) in enumerate(zip(starts, "We can do it. We have the time.".split()))]
            end = 4 * fps
            sc = st.Scene(0, end, [st.Said(0, ws[:4]), st.Said(1, ws[4:])], shots=[st.Shot(0, end, 0, None, 0, None)])
            blank = np.zeros((end, 90, 160), np.uint8)
            maps = st.Maps(blank, blank, [False] * end, blank)
            cfg = st.settings(SimpleNamespace(p=lambda key: {}))
            under = SimpleNamespace(covered=lambda f: 0, spans=[], fps=fps, lit={})
            rows = st.plan_scene(sc, maps, cfg, (640, 360), fps, {}, [], under, {})
            one, two = rows
            assert one["f1"] == two["f0"] == round(starts[4] * fps)
            assert [w["w"] for r in rows for w in r["words"]] == list(range(8))


def test_a_different_caption_waits_for_the_large_words_to_leave():
    from rushes.stages.captions import frame_ms

    for fps in (24, 25, 30, 50, 60):
        for hold in (1, 3, 10, 16):
            end = 2 * fps + hold
            subs = lines((490, 1990, "The train leaves at noon."), (1990, 3990, "Please bring your coat."))
            frames = [(round(fps / 2), 2 * fps), (2 * fps, 4 * fps)]
            groups = [{"w0": 0, "w1": 4, "f0": frames[0][0], "f1": end}]
            aside = step_aside(subs, [(0, 4), (5, 8)], frames, groups, fps)
            assert [(e.start, e.text) for e in subs] == [(frame_ms(end, fps), "Please bring your coat.")]
            assert aside[-1][1] == frame_ms(end, fps) / 1000


def test_rejection_follows_the_footage(tmp_path):
    for k in range(5):
        source = tmp_path / f"crowd{k}.mp4"
        source.write_bytes(b"crowd")
        span = {"file": str(source), "clip": "span-0000.mkv", "clip_f0": k, "f0": 0, "f1": 80}

        def key(span=span, **changes):
            return st.clips_over([{**span, **changes}], 10, 50)

        before = key()
        assert key(clip="span-0001.mkv") == before
        assert key(clip_f0=k + 75) != before
        other = tmp_path / "sky.mp4"
        other.write_bytes(source.read_bytes())
        assert key(file=str(other)) != before
        source.write_bytes(b"sky")
        assert key() != before


def test_a_single_clear_face_counts_and_nearby_frames_are_checked(run, monkeypatch):
    from rushes.engines import matte_mediapipe
    from rushes.stages.qa import large_type_family

    ctx, doc = run(faces=(), edits=[{"t": 0.5, "text": "The train leaves at one."}])
    g = doc["groups"][0]
    assert g["edited"]
    w = g["words"][0]
    f = (g["f0"] // 5 + 2) * 5
    r = finished(ctx, doc)
    seen = set()

    def detect(_ctx, frames):
        seen.update(k for k, _ in frames)
        return [(k, word_box(w)) for k, _ in frames if k == f]

    monkeypatch.setattr(st, "faces_at", detect)
    monkeypatch.setattr(matte_mediapipe, "skin", lambda *_: None)
    large_type_family(r)
    assert not r.gates["large_type"] and r.info["large_type"]["over_faces"][0]["frame"] == f
    assert {f - 1, f + 1} <= seen
    assert r.info["large_type"]["refused"][0]["fault"] == "face"


def test_contrast_below_four_and_a_half_fails_even_if_it_rounds_up(run, monkeypatch):
    from rushes.bigtype import check
    from rushes.stages.qa import large_type_family

    ctx, doc = run(faces=())
    r = finished(ctx, doc)
    for ratio in (3.75, 4.499, 4.5):
        monkeypatch.setattr(check, "contrast_of", lambda *args, c=ratio: c)
        large_type_family(r)
        assert r.gates["large_type"] == (ratio >= 4.5)
        assert bool(r.info["large_type"]["refused"]) == (ratio < 4.5)


def test_a_settled_frame_can_fail_only_on_a_phone(run, monkeypatch):
    from rushes.bigtype import check
    from rushes.stages import matte, qa

    ctx, doc = run(faces=(), cuts=(1.6,))
    r = finished(ctx, doc)
    word = check.glyphs(doc, r.size)[0]
    at = word.f0 + 1
    decode = matte.decode_range

    def frames(path, start, end, *args, **kwargs):
        for f, rgb in enumerate(decode(path, start, end, *args, **kwargs), start):
            if f == at:
                rgb = rgb.copy()
                part = rgb[word.y, word.x]
                part[:] = np.where(word.ink[..., None], 126, 20)
                assert check.contrast_of(rgb.mean(axis=2), word) > 4.5
            yield rgb

    monkeypatch.setattr(matte, "decode_range", frames)
    qa.large_type_family(r)
    assert not r.gates["large_type"]
    assert r.info["large_type"]["lowest"]["frame"] == at
    assert r.info["large_type"]["refused"][0]["fault"] == "faint"


def test_planning_measures_the_drawn_letters_during_a_zoom(monkeypatch):
    from rushes.bigtype import check

    fps, size = 25, (640, 360)
    word = {"text": "engine", "f": 12, "level": "plain", "x": 0.4, "y": 0.5, "width": 0.16, "size": 0.09}
    row = {"id": "type:0", "f0": 12, "f1": 75, "box": [0.4, 0.4, 0.16, 0.14], "words": [word]}
    sc = st.Scene(0, 100, [], shots=[st.Shot(0, 50, 0, None, 0, None), st.Shot(50, 100, 1, None, 0, None)])
    grey = np.full((100, 90, 160), 20, np.uint8)
    grey[50:] = 40
    under = object.__new__(st.Under)
    under.segs = [Seg(0, 50, 1, 1.35), Seg(50, 100, 1.1, 1.6)]
    under.fit, under.fps, under.spans, under.lit = st.Fit(0, 1, 0, 1), fps, [], {}
    under.pieces = sc.shots
    patch = np.full((360, 640), 40, np.uint8)
    patch[135:190, 260:345] = 240
    grey[53] = under.warp(patch, 53, st.P.WHOLE, (160, 90))
    maps = st.Maps(np.zeros_like(grey), grey, [False] * 100, np.zeros_like(grey))
    cfg = st.settings(SimpleNamespace(p=lambda _: {}))
    measured = []
    real = check.contrast_of

    def measure(frame, glyph, *args, **kwargs):
        measured.append((frame.shape[1], glyph.text))
        return real(frame, glyph, *args, **kwargs)

    monkeypatch.setattr(check, "contrast_of", measure)
    deep, low = st.shade_for(sc, [row], maps, cfg, size, st.INK, under)
    assert measured.count((360, "engine")) >= 50
    assert deep.wash["type:0", 50] > deep.wash["type:0", 0] and low >= 4.5


def test_keep_other_languages_in_captions(ctx_factory):
    ctx = ctx_factory(**{"graphics.type": {"where": "all"}, "transcribe.language": "auto"})
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "confirmed": "ja"})
    st.spokentype(ctx)
    doc = read_artifact(ctx.w("type.json"), "type")
    assert doc["where"] == "off" and not doc["groups"] and not doc["scenes"]
