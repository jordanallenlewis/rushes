"""Paper and speaker on the output clock."""

import numpy as np
import pytest

from rushes.scenes import build, play, say
from rushes.scenes.panel import document, layout
from rushes.scenes.panel.blocks import Drawing
from rushes.scenes.panel.page import Film, Page, pictures
from rushes.scenes.style import Style, palette
from rushes.timeline import Piece


def sheet(first=17, last=40, side="auto", mode="panel", face=0.56):
    track = layout.timeline(
        (480, 270), (480, 270), [(face, 0.4, 0.12, 0.2)] * 57, {"side": side, "layout": mode}, 25, first, last
    )
    style = Style(palette("#f7f7f5", "#000000", "#000000"))
    return Page({"objects": {}}, build.Say([], [], []), 25, style, track)


@pytest.mark.parametrize("face,side", [(0.56, "left"), (0.4, "right")])
def test_push(face, side):
    page = sheet(face=face)
    page.heads("The garden", "(02)", "Fruit trees")
    film = Film(page.finish())
    assert film.timeline["side"] == side
    cam = np.full((270, 480, 3), 50, np.uint8)
    for f, row in enumerate(film.timeline["frames"]):
        x, _, w, h = row["camera"]
        a, _, cw, ch = row["crop"]
        assert cw * h == w * ch
        assert 0 <= a <= 480 - cw
        if f <= 17:
            assert 480 - w == round(320 * layout.PUSH[f])
        if 17 <= f <= 40:
            assert abs(face * 480 - a - w / 2) <= 0.5
        image = film.frame(f, cam)
        assert np.all(image[:, x : x + w] == 50)
        assert np.sum(image[120, :, 0] == 247) == 480 - w
    assert np.all(film.frame(0, cam) == cam)
    assert np.all(film.frame(56, cam) == cam)
    assert (film.frame(24, cam)[:, :, 0] < 247).sum() > 160 * 270


def test_follow_through_cuts():
    pieces = [Piece("main", 0, 2, 0, 2, 0, 2 * 25), Piece("main", 5, 6, 2, 3, 50, 75)]
    track = {
        "faces": [
            {"t": t, "box": [x - 0.05, 0.2, 0.1, 0.3]}
            for t, x in [(0, 0.3), (0.8, 0.4), (1, 0.68), (1.8, 0.6), (5, 0.35), (5.8, 0.42)]
        ],
        "scenes": [{"t": 1}],
    }
    faces = layout.follow(track, pieces, 25, 0, 75)
    assert [faces[k][0] for k in (10, 24, 25, 49, 50)] == pytest.approx([0.35, 0.4, 0.68, 0.6, 0.35])
    for row, face in zip(layout.timeline((960, 540), (1920, 1080), faces, {}, 25, 0, 74)["frames"], faces):
        x, _, w, _ = row["crop"]
        assert abs(x + w / 2 - face[0] * 1920) <= 0.5
    assert layout.span(1, 2, 25, 3) == (8, 66)


def test_full():
    page = sheet(mode="full")
    image = Film(page.finish()).frame(22, np.zeros((270, 480, 3), np.uint8))
    assert np.all(image == [247, 247, 245])


def drawing(text, steps):
    words = [say.Word(i * 0.48, i * 0.48 + 0.4, w) for i, w in enumerate(text.split())]
    doc = document.read({"page": {}, "steps": steps}, words, True)
    voice = build.Say([17 + i * 12 for i in range(len(words))], [27 + i * 12 for i in range(len(words))], text.split())
    n = len(words) * 12 + 52
    timeline = layout.timeline((480, 270), (480, 270), [(0.5, 0.4, 0.1, 0.2)] * n, {}, 25, 17, n - 17)
    obj = Drawing(doc, voice, 25, sheet().style, timeline)
    return obj.draw()


@pytest.mark.parametrize("kind", ["flow", "grid", "check", "list", "frame"])
def test_blocks(kind):
    score = drawing("Tree Boat Fish House", [{"do": kind, "label": [i, i], "word": i} for i in range(4)])
    assert [n["on"][0] for n in score["nodes"] if "_text" in n] == (
        [17, 17, 29, 29, 41, 41, 53, 53] if kind == "list" else [17, 29, 41, 53]
    )
    assert play.moment(score, 16) == []
    if kind == "flow":
        assert len([n for n in score["nodes"] if n.get("head") == [[0, 1.7, "lin"]]]) == 3
    image = Film(score).frame(75, np.zeros((270, 480, 3), np.uint8))
    assert (image[:, :320, 0] < 200).sum() > 300


@pytest.mark.parametrize("n", range(1, 7))
def test_places(n):
    drawing("One two three four five six", [{"word": i, "do": "heading", "of": f"title{i}", "label": [i, i]} for i in range(n)])


@pytest.mark.parametrize(
    "kind,text,last",
    [
        ("counter", "one thousand seats", 1),
        ("split", "three of ten people", 2),
        ("row", "6 files", 0),
        ("bars", "25 percent complete", 1),
    ],
)
def test_figures(kind, text, last):
    score = drawing(text, [{"do": kind, "number": [0, last], "label": [last + 1, last + 1], "word": last}])
    assert score["facts"][0]["f"] == 17 + last * 12
    if kind == "counter":
        n = next(n for n in score["nodes"] if n["kind"] == "number")
        assert play.value(n["value"], 17 + last * 12) == 0
        assert play.value(n["value"], 65) == 1000
    Film(score).frame(70, np.zeros((270, 480, 3), np.uint8))


def test_replace_and_clear():
    score = drawing(
        "Open work pause closed Write this down",
        [
            {"do": "heading", "word": 0, "label": [0, 0]},
            {"do": "device", "word": 0, "state": "open"},
            {"do": "heading", "word": 2, "label": [2, 2]},
            {"do": "device", "word": 3, "state": "closed"},
            {"do": "clear", "word": 4},
            {"do": "type", "word": 4, "label": [4, 6]},
        ],
    )
    first, second, *_ = [n for n in score["nodes"] if "_text" in n]
    assert first["on"][1] == second["on"][0] == 45
    assert second["on"][1] == 69


def test_photo(tmp_path):
    import cv2

    (tmp_path / "pictures").mkdir()
    cv2.imwrite(str(tmp_path / "pictures" / "sky.png"), np.full((60, 100, 3), [200, 50, 25], np.uint8))
    score = drawing("Sky", [{"word": 0, "do": "frame", "file": "sky.png", "label": [0, 0]}])
    pictures(score, tmp_path)
    img = Film(score).frame(42, np.zeros((270, 480, 3), np.uint8))
    assert list(img[108, 160]) == [25, 50, 200]


def test_planning(monkeypatch):
    from rushes.scenes import make
    from rushes.scenes.panel import plan
    from tests.scene_words import PLAIN, timed
    from tests.test_scenes_write import _answers

    assert not plan.choose(timed(PLAIN), {}, [], 20, 0)
    words = timed("First plant seeds. Second add water. Third wait.", 1.01)
    assert not plan.choose(words, {}, [(0, 2)], 3, 1)
    (s,) = plan.choose(words, {}, [], 1, 0)
    assert [item["do"] for item in s.doc["steps"]] == ["list"] * 3
    for extra in (
        {"text": "Not said"},
        {"label": [0, 100]},
        {"file": "outside.jpg"},
        {"icon": "user"},
        {"number": [0, 0], "do": "counter"},
    ):
        bad = {"page": {}, "steps": [{"word": 0, "do": "heading", "label": [0, 0], **extra}]}
        assert document.problems(bad, words)
        _answers(monkeypatch, bad)
        assert plan.improve({}, words, s.doc)[0] == s.doc
    model = {"page": {}, "steps": [{"word": 0, "do": "heading", "label": [0, 2]}]}
    _answers(monkeypatch, model)
    made = plan.make(s, words, 25, 7, make.style_of({"style": "paper-panel"}), (480, 270), {}, {}, [], (480, 270), "(01)", cfg={})
    assert made.writer["by"] == "model" and made.doc == model
    assert made.f0 + made.score["facts"][0]["f"] == 26


@pytest.mark.parametrize("cam", [False, True])
def test_stage(ctx_factory, tmp_path, cam):
    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.stages import scenes
    from tests.test_layout_stage import _ctx

    ctx, _ = _ctx(
        ctx_factory,
        tmp_path,
        cam=cam,
        sents=[("A seed becomes a tree.", 3.5)],
        **{"scenes.enabled": True, "scenes.style": "paper-panel", "render.width": 320, "render.height": 180},
    )
    ctx.stage = "scenes"
    scenes.scenes(ctx)
    record = read_artifact(ctx.w("scenes.json"), "scenes")
    assert not record["skipped"], record["skipped"]
    (row,) = record["scenes"]
    assert row["style"] == "paper-panel" and row["side"] == "left"
    assert count_frames(ctx.outdir / row["clip"]) == row["f1"] - row["f0"]
    assert ctx.w("analysis.json") in scenes._inputs(ctx)


def test_widen_and_screen():
    faces = [(0.52, 0.4, 0.12, 0.25)] * 170
    track = layout.timeline(
        (480, 270), (480, 270), faces, {"changes": [(25, "full"), (55, "panel"), (80, "screen"), (125, "panel")]}, 25, 17, 150
    )
    rows = track["frames"]
    assert rows[45]["camera"][0] == 480
    assert rows[75]["camera"] == rows[149]["camera"] == (320, 0, 160, 270)
    assert rows[100]["paper"][1] == -270 and rows[100]["screen"] == (12, 40, 336, 189)
    assert rows[90]["stage"] == pytest.approx(0.57)
    page = Page({"objects": {}}, build.Say([], [], []), 25, sheet().style, track)
    film = Film(page.finish())
    cam = np.full((270, 480, 3), 90, np.uint8)
    screen = np.full_like(cam, 180)
    for f in range(170):
        image = film.frame(f, cam, screen)
        if 100 <= f < 125:
            assert image[120, 200, 0] == 180
            assert image[120, 411, 0] == 90
        if 42 <= f < 55:
            assert image.min() == 245


def test_chapter_and_demo():
    from rushes.scenes.panel import plan
    from tests.scene_words import timed

    words = timed("Chapter one. Click the button to save your work.", 1)
    chapter, demo = plan.candidates(words, {"chapter_page": True, "screen": True})
    assert not plan.candidates(words, {})
    assert plan.folio([demo, chapter, demo, chapter], 3) == "(02 / 02)"
    cam = np.full((270, 480, 3), 100, np.uint8)
    for s in (chapter, demo):
        made = plan.make(s, words, 25, 10, sheet().style, (480, 270), {}, {}, [], (480, 270), "(01)")
        film = Film(made.score)
        if s is chapter:
            assert made.f1 - made.f0 >= 30
            assert film.frame(0, cam).max() == 100
            assert film.frame(10, cam)[0, 0, 0] == 247
        else:
            with pytest.raises(ValueError, match="screen recording"):
                film.frame(24, cam)
            assert film.frame(24, cam, cam)[0, 0, 0] > 200


def test_profile():
    from rushes import profiles
    from rushes.scenes.make import style_of

    p = profiles.load("paper-panel")
    assert not profiles.validate(p)
    assert p.get("captions.burn") is False and p.get("moves.style") == "off"
    assert not p.get("moves.cover_screen_cuts")
    cfg = p.section("scenes")
    assert cfg["enabled"] and cfg["style"] == "paper-panel"
    assert cfg["share"] == pytest.approx(2 / 3)
    assert style_of(cfg).palette["paper"] == "#f7f7f5"
    assert style_of({**cfg, "dark": True}).palette["ink"] == "#f7f7f5"


def test_storyboard_edits(tmp_path, monkeypatch):
    from rushes import profiles
    from rushes.storyboard import drawn, large_type
    from tests.test_scenes_storyboard import FIRST, board

    doc, said = board()
    doc["beats"] = doc["beats"][:1]
    doc["beats"][0]["at"]["t1"] = 7
    said["p0"]["words"] = [
        [t, 1 + i * 0.5, 1.45 + i * 0.5] for i, t in enumerate("A seed becomes a tree. Then we click save.".split())
    ]
    profile = profiles.load("paper-panel")
    monkeypatch.setattr(large_type, "faces", lambda *a: [(i / 5, [[0.25, 0.2, 0.1, 0.2]], None) for i in range(35)])

    def see(row=None, views=None):
        return drawn.scenes_of(
            doc,
            said,
            {"scenes/1": row} if row else {},
            profile,
            FIRST,
            False,
            take=tmp_path,
            sources={"talk.mp4": {**FIRST, "light": [True], "key": "abc"}},
            run=tmp_path,
            views=views,
        )

    (auto,) = see()
    panel = auto["score"]["panel"]
    assert panel["side"] == "right"
    assert panel["frames"][30]["crop"] == [256, 0, 640, 1080]
    assert see({"t": 1, "hide": True}) == []
    row = {"t": 1, "words": 4, "scene": {"page": {"side": "left"}, "steps": [{"do": "heading", "word": 0, "text": "A garden"}]}}
    (hand,) = see(row)
    assert hand["score"]["panel"]["side"] == "left" and hand["entry"] == "scenes/1"
    (moved,) = see({**row, "t": 2})
    assert moved["at"] == pytest.approx(hand["at"] + 1)
    screen = {"file": "screen.mp4", "offset": 0.1}
    (demo,) = see(
        {"t": 1, "words": 7, "scene": {"page": {"layout": "screen"}, "steps": [{"word": 0, "do": "screen"}]}},
        {"talk.mp4": {"screen": screen}},
    )
    assert demo["score"]["panel"]["screen"] == screen


def test_screen_pair():
    from rushes import profiles
    from rushes.storyboard.drawn import views_of

    cam = {
        "kind": "video",
        "name": "cam.mp4",
        "words": [{}],
        "shots": [{"t0": 0}, {"t0": 1}],
        "role": "screen",
        "same_as": "screen.mp4",
        "offset": 0.2,
    }
    screen = {"kind": "video", "name": "screen.mp4", "shots": [], "role": "talk"}
    views = views_of([screen, cam], profiles.load("paper-panel").get("ingest.cam"))
    assert views["cam.mp4"] == {"cuts": [1], "screen": {"file": "screen.mp4", "offset": -0.2}}
    assert cam["role"] == "talk" and screen["role"] == "screen"


@pytest.mark.parametrize("src", [(960, 540), (540, 960)])
def test_upright(src):
    faces = [(0.5, 0.43, 0.16, 0.37)] * 170
    track = layout.timeline(
        (540, 960), src, faces, {"changes": [(25, "full"), (55, "panel"), (80, "screen"), (125, "panel")]}, 25, 17, 150
    )
    rows = track["frames"]
    for f in [*range(25), *range(146, 170)]:
        view = rows[f]
        _, y, w, h = view["paper"]
        assert w == 540 and y + h == view["camera"][1]
        x, t, cw, ch = view["crop"]
        assert t <= src[1] * 0.245 and t + ch >= src[1] * 0.615
        assert abs(x + cw / 2 - src[0] / 2) <= 0.5
        assert abs(cw * view["camera"][3] - ch * 540) <= 540
    assert rows[45]["camera"][1] == 960
    assert rows[17]["paper"][3] == (640 if src[0] > src[1] else 551)
    assert rows[101]["screen"][1] + rows[101]["screen"][3] < rows[101]["camera"][1]
    page = Page({"objects": {}}, build.Say([], [], []), 25, sheet().style, track)
    film = Film(page.finish())
    cam = np.full((src[1], src[0], 3), 80, np.uint8)
    screen = np.full((540, 960, 3), 150, np.uint8)
    assert film.frame(20, cam)[800, 270, 0] == 80
    assert film.frame(20, cam)[400, 270, 0] == 247
    stage = film.frame(101, cam, screen)
    assert stage[200, 270, 0] == 150 and stage[600, 270, 0] == 80


@pytest.mark.parametrize("size", [(540, 960), (960, 540)])
def test_cards_never_cross(size):
    for side in ("left", "right"):
        for mode in ("panel", "screen"):
            page = {"side": side, "layout": mode, "changes": [(25, "screen"), (65, "panel")]}
            track = layout.timeline(size, (960, 540), [(0.5, 0.4, 0.15, 0.2)] * 120, page, 25, 20, 100)
            for v in track["frames"]:
                if "screen" not in v:
                    continue
                x, y, w, h = v["camera"]
                l, t, sw, sh = v["screen"]
                assert x + w <= l or l + sw <= x or y + h <= t or t + sh <= y


def test_clean_exit():
    from rushes.scenes.panel import plan
    from tests.scene_words import timed

    words = timed("A seed becomes a tree.", 1)
    (s,) = plan.candidates(words)
    made = plan.make(s, words, 25, 10, sheet().style, (480, 270), {}, {}, [], (480, 270), "(01)")
    assert any("_text" in n for n in made.score["nodes"])
    assert all(n["on"][1] <= made.f1 - made.f0 - 10 for n in made.score["nodes"] if "_text" in n)


def test_face_near_edge():
    for fx in (0.09, 0.91):
        shots = layout.timeline((960, 540), (960, 540), [(fx, 0.42, 0.1, 0.28)] * 60, {}, 25, 17, 40)
        for view in shots["frames"][17:41]:
            x, y, w, h = view["crop"]
            assert abs(x + w / 2 - 960 * fx) < 1
            assert y <= 0.28 * 540 and y + h >= 0.56 * 540
            assert abs(w / h - 320 / 540) < 0.01


@pytest.mark.parametrize(
    "text,kind",
    [
        ("Checklist: cut, mix, and export.", "check"),
        ("We are 75 percent done.", "bars"),
        ("Here are pens, boats and trees.", "grid"),
        ("The laptop closes.", "device"),
        ("We have 1000 seats.", "counter"),
        ("Three of ten people voted.", "split"),
        ("She has 5 cats and 6 dogs.", "row"),
    ],
)
def test_supported_thought(text, kind):
    from rushes.scenes.panel import plan
    from tests.scene_words import timed

    words = timed(text, 1)
    (s,) = plan.choose(words, {}, [], 1, 0)
    made = plan.make(s, words, 25, 10, sheet().style, (480, 270), {}, {}, [], (480, 270), "(01)")
    assert made.score["facts"][0]["do"] == kind
    for step in made.score["facts"]:
        assert 0 <= (made.f0 + step["f"]) / 25 - words[step["word"]].t0 < 0.3
