"""A screen recording stays whole and still, and goes closer only for a reason: on an editor, a browser, a design
program, slides and a terminal, at 1080p and 4K, with and without a presenter picture burned into the corner."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, features

from rushes.picture import moves as M
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.render.camera import sample
from rushes.screen import MIN_CLOSE, calm_views, median_chrome_bounds, screen_evidence, text_lines
from rushes.screen_samples import SCREEN_SAMPLE_W
from rushes.stages import moves as stage
from rushes.stages import qa

from .screen_kinds import KINDS, draw

FPS = 30.0
HD, UHD = (1920, 1080), (3840, 2160)


def pieces_of(seconds: list[float]) -> list[dict]:
    out, t = [], 0.0
    for i, s in enumerate(seconds):
        out.append({"src0": t + i, "src1": t + i + s, "out0": t, "out1": t + s, "f0": round(t * FPS), "f1": round((t + s) * FPS),
                    "rush": "main"})  # fmt: skip
        t += s
    return out


def plan(tmp_path, monkeypatch, at, size, *, seconds=(6.0, 5.0, 7.0), over=(), edits=None, boxes=False):  # noqa: ANN001, ANN201, PLR0913
    """``screen_plan`` over a recording whose picture at a source time is ``at(t)`` (a ``screen_kinds.Screen``)."""
    source = tmp_path / "screen.mkv"
    source.touch()
    small = (SCREEN_SAMPLE_W, round(SCREEN_SAMPLE_W * size[1] / size[0]))
    read_words: list[tuple[Image.Image, list[dict]]] = []

    def batch(*_a):  # noqa: ANN002, ANN202
        def read(_path, t, _size, proxy=False):  # noqa: ANN001, ANN202
            screen = at(t)
            if not proxy:
                return screen.image
            im, k = screen.image.resize(small), small[0] / size[0]
            read_words.append((im, [{**b, "box": [v * k for v in b["box"]]} for b in screen.boxes]))
            return im

        return read, {}, {}

    def ocr(im):  # noqa: ANN001, ANN202
        return (next(w for i, w in read_words if i is im), "tesseract") if boxes else ([], "heuristic")

    monkeypatch.setattr(stage, "_screen_batch", batch)
    monkeypatch.setattr(stage, "ocr_boxes", ocr)
    overrides = ["camoverlay.enabled=false", "render.width=1920", "render.height=1080", *over]
    profile = load("base", hardware="cpu", overrides=overrides)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=profile)
    pieces = pieces_of(list(seconds))
    ingest = {"main": str(source), "offsets": {"main": 0.0}}
    doc, moves, screens = stage.screen_plan(ctx, ingest, {"pieces": pieces}, {}, [], size[0] / 1920, size, FPS, edits=edits)
    return doc, moves, screens, pieces


def views(moves: list[dict], pieces: list[dict]) -> list[tuple]:
    """The view on every frame of the edit."""
    return list(zip(*sample(M.segments(moves), pieces[-1]["f1"]), strict=True))


def working(kind: str, size: tuple[int, int], px: float, camera: bool = False):  # noqa: ANN201
    """A recording in which a little more is typed every few seconds."""
    return lambda t: draw(kind, size, px, step=int(t // 4), camera=camera)


@pytest.mark.parametrize("camera", [False, True], ids=["plain", "with-camera"])
@pytest.mark.parametrize(("size", "px"), [(HD, 14), (UHD, 28)], ids=["1080p", "4K"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_readable_screen_stays_whole_and_still(tmp_path, monkeypatch, kind, size, px, camera):
    doc, moves, screens, pieces = plan(tmp_path, monkeypatch, working(kind, size, px, camera), size, boxes=True)
    assert screens == set(range(len(pieces)))  # every kind is recognised as a screen
    assert moves == [] and not doc["chrome_crop"]["crop"]
    (view,) = doc["framing"]
    assert view["view"] == "whole" and view["zoom"] == 1.0 and "whole screen stays" in view["reason"]


@pytest.mark.parametrize("camera", [False, True], ids=["plain", "with-camera"])
@pytest.mark.parametrize("kind", [k for k in KINDS if k != "slides"])
def test_small_text_gets_a_close_up_that_stays(tmp_path, monkeypatch, kind, camera):
    """A 4K desktop at its native size: 14 px text is 7 px on a 1080p picture."""
    doc, moves, _screens, pieces = plan(tmp_path, monkeypatch, working(kind, UHD, 14, camera), UHD)
    assert moves and all(m["kind"] == "screen-reframe" for m in moves)
    close = [v for v in doc["framing"] if v["view"] == "close"]
    assert close and all(MIN_CLOSE <= v["zoom"] <= 2.6 and "too small to read" in v["reason"] for v in close)
    path = views(moves, pieces)
    for p in pieces[1:]:  # no step at any cut: a view that changes there eases in after it
        assert max(abs(a - b) for a, b in zip(path[p["f0"]], path[p["f0"] - 1])) < 0.01
    held: list[tuple[float, float]] = []
    for m in (m for m in moves if m["ease"] == "hold"):
        # Pillow on Windows sets these letters without raqm, a little wider: the close-up starts just before a cut there
        # and is held over it (the view does not change at a cut: checked above).
        if held and held[-1][1] == m["out0"] and not features.check("raqm"):
            held[-1] = (held[-1][0], m["out1"])
        else:
            held.append((m["out0"], m["out1"]))
    assert all(out1 - out0 >= 2.5 for out0, out1 in held)


def test_large_slides_stay_whole_on_a_4k_desktop(tmp_path, monkeypatch):
    _doc, moves, _screens, _pieces = plan(tmp_path, monkeypatch, working("slides", UHD, 14), UHD)
    assert moves == []


def test_two_moments_of_one_screen_get_exactly_the_same_close_up(tmp_path, monkeypatch):
    """The same lines worked on in every piece, a little further each time: one view, not several near-equal ones."""
    _doc, moves, _s, _p = plan(tmp_path, monkeypatch, working("terminal", UHD, 14), UHD, seconds=(5, 5, 5, 5))
    assert len({(m["scale1"], *m["centre"][1]) for m in moves}) == 1


def test_no_close_up_without_pixels_for_one(tmp_path, monkeypatch):
    """A nudge is not a close-up: with a zoom cap of 1.1x the screen stays whole, and the reason says why."""
    doc, moves, _s, _p = plan(tmp_path, monkeypatch, working("editor", HD, 9), HD, over=["screen.max_zoom=2.2"])
    assert moves == [] and "no spare pixels" in doc["framing"][0]["reason"]


def test_the_profile_can_ask_for_close_ups_or_for_none(tmp_path, monkeypatch):
    doc, moves, _s, _p = plan(tmp_path, monkeypatch, working("editor", HD, 14), HD, over=["screen.reframe=follow"])
    assert moves and doc["framing"][0]["zoom"] == 1.25 and "follow" in doc["framing"][0]["reason"]
    _doc, moves, screens, _p = plan(tmp_path, monkeypatch, working("editor", UHD, 14), UHD, over=["screen.reframe=off"])
    assert moves == [] and screens == set()


def test_an_edit_can_ask_for_a_close_up_on_a_still_screen(tmp_path, monkeypatch):
    """A framing in edits.json works at a moment that has no move, from there to the end of its piece."""
    asked = {"kind": "screen-reframe", "t": 9.0, "scale": 1.2, "centre": [0.3, 0.45]}
    doc, moves, _s, pieces = plan(tmp_path, monkeypatch, working("editor", HD, 14), HD, edits=[asked])
    assert {m["piece"] for m in moves} == {1} and moves[-1]["scale1"] == 1.2 and moves[-1]["f1"] == pieces[1]["f1"]
    assert moves[-1]["centre"][1] == [0.416667, 0.45] and "framed in review" in moves[-1]["reason"]
    assert any(v["view"] == "close" and "the edit asks" in v["reason"] for v in doc["framing"])


def narrow_page(t: float):  # noqa: ANN201
    """A browser whose page has wide empty margins."""
    s = draw("browser", HD, 14, step=int(t // 4))
    s.image.paste((250, 250, 251), (0, 74, 340, 1080))
    s.image.paste((250, 250, 251), (1600, 74, 1920, 1080))
    s.boxes = [b for b in s.boxes if b["box"][1] < 70 or 340 < b["box"][0] < 1600]
    return s


def test_browser_bars_are_cropped_once_or_not_at_all(tmp_path, monkeypatch):
    """The bars of a browser are left out only when nothing else goes with them; the whole recording gets one view."""
    doc, moves, _s, pieces = plan(tmp_path, monkeypatch, narrow_page, HD, boxes=True)
    assert doc["chrome_crop"]["crop"] and "nothing else is lost" in doc["chrome_crop"]["reason"]
    assert len(moves) == len(pieces) and len(set(views(moves, pieces))) == 1 and moves[0]["scale0"] > 1.0
    doc, moves, _s, _p = plan(tmp_path, monkeypatch, working("browser", HD, 14), HD, boxes=True)
    assert moves == [] and "cut content" in doc["chrome_crop"]["reason"]


def test_the_profile_decides_about_browser_bars(tmp_path, monkeypatch):
    over = ["screen.crop_chrome=true"]  # left out whatever goes with them, and still one view
    doc, moves, _s, pieces = plan(tmp_path, monkeypatch, working("browser", HD, 14), HD, boxes=True, over=over)
    assert doc["chrome_crop"]["crop"] and len(set(views(moves, pieces))) == 1 and moves[0]["scale0"] > 1.0
    _doc, moves, _s, _p = plan(tmp_path, monkeypatch, narrow_page, HD, boxes=True, over=["screen.crop_chrome=false"])
    assert moves == []


@pytest.mark.parametrize("kind", ["editor", "design"])
def test_a_programs_own_menu_is_no_browser_bar(kind):
    screen = draw(kind, HD, 14)
    found = median_chrome_bounds([screen.image] * 3, [screen.boxes] * 3)
    assert found["named"] == [] and found["ocr_hits"] == [] and found["content"][1] == 0


def test_text_lines_measure_small_letters_and_ignore_pictures():
    for size, px in ((HD, 14), (UHD, 14), (UHD, 28)):
        lines = text_lines(draw("terminal", size, px, step=2, camera=True).image)
        assert len(lines) == 15 and all(0.5 * px <= ln["letter"] <= 0.8 * px for ln in lines)


def test_a_camera_picture_is_never_taken_for_a_screen():
    rng = np.random.default_rng(3)
    ramp = np.linspace(40, 200, 1920, dtype=np.float32)[None, :, None].repeat(1080, 0).repeat(3, 2)
    a, b = (Image.fromarray((ramp + rng.normal(0, 2, ramp.shape)).clip(0, 255).astype(np.uint8)) for _ in range(2))
    assert not screen_evidence(a, b)["screen"]
    assert not screen_evidence(Image.new("RGB", HD), Image.new("RGB", HD))["screen"]  # a covered lens


def row(t0, t1, *, close=True, zoom=2.0, centre=(0.3, 0.3), subject=(0.2, 0.2, 0.1, 0.1)):  # noqa: ANN001, ANN201
    if not close:
        return {"t0": t0, "t1": t1, "close": False, "zoom": 1.0, "centre": [0.5, 0.5], "subject": None}
    return {"t0": t0, "t1": t1, "close": True, "zoom": zoom, "centre": list(centre), "subject": list(subject)}


def test_a_close_up_stays_while_it_shows_its_subject():
    elsewhere = row(10, 15, centre=(0.7, 0.7), subject=(0.65, 0.65, 0.1, 0.1))
    got = calm_views([row(0, 5), row(5, 10, centre=(0.36, 0.34), zoom=2.1), elsewhere])
    assert got[0]["centre"] == got[1]["centre"] == [0.3, 0.3] and got[1]["zoom"] == 2.0
    assert got[2]["centre"] == [0.7, 0.7]


def test_a_view_shorter_than_the_hold_gives_way_and_a_known_view_is_reused():
    got = calm_views([row(0, 6, close=False), row(6, 8), row(8, 14, close=False), row(14, 20), row(20, 26, close=False),
                      row(26, 32, centre=(0.33, 0.31))])  # fmt: skip
    assert [r["close"] for r in got] == [False, False, False, True, False, True]
    assert got[5]["centre"] == got[3]["centre"]


def test_screen_cuts_never_move_the_picture():
    pieces = pieces_of([4.0] * 4)
    cfg = {"style": "subtle", "headroom": 2.0, "screen_main": True, "screen_pieces": [0, 1, 2, 3], "transition_s": 0.4,
           "join_motion": {1: 0.0, 2: 0.01, 3: 0.4}}  # fmt: skip
    got = M.plan(pieces, [], [], FPS, cfg)
    assert got.moves == [] and [d["f"] for d in got.dissolves] == [pieces[2]["f0"]]
    assert [c.get("coverage") for c in got.cuts] == [None, "crossfade", None]
    assert "looks the same" in got.cuts[0]["exempt"] and "too much of one part" in got.cuts[2]["exempt"]
    assert all(M.gates(got.doc())[0].values())


def test_a_dissolve_never_ghosts_the_presenter_in_the_corner():
    a = np.zeros((90, 160), np.uint8)
    face, dots = a.copy(), a.copy()
    face[68:84, 134:142] = 200  # under 1% of the screen, all of it in the presenter's picture
    dots[::12, ::12] = 200  # as many pixels, all over the screen
    assert M.pose_distance(a, face) < 0.03 < M.screen_distance(a, face)
    assert M.screen_distance(a, dots) == M.pose_distance(a, dots) < 0.03
    assert M.screen_distance(a, a) == 0.0


def test_qa_asks_no_calm_screen_to_move(ctx_factory, monkeypatch):
    run = qa.QARun(ctx_factory(), {"max_static_s": 20.0}, None, {})
    decisions = [{"source": "screen", "f0": 0, "f1": 1800, "piece": 0, "reason": "measured", "measures": {}}]
    doc = {"enabled": True, "decisions": decisions, "segments": [], "chrome_crop": {"crop": False, "reason": "it stays"}}
    edl = {"fps": FPS, "out_fps": FPS, "runtime": 90.0, "pieces": []}
    run._arts |= {"work/edl.json": edl, "work/moves.json": {"moves": []}, "work/screen.json": doc}
    monkeypatch.setattr("rushes.overlays.load", lambda _ctx, owners=None: [])
    qa.static_stretch_gate(run)
    assert [(s["t0"], s["t1"]) for s in run.info["static_stretch"]["stretches"]] == [(60.0, 90.0)]  # the camera part only
    screen = draw("browser", (960, 540), 10)
    run._arts |= {"work/layout.json": {}, "work/broll.json": {}, "out/master.json": {}}
    monkeypatch.setattr(qa, "_screen_sample", lambda *_a: screen.image)
    monkeypatch.setattr(qa, "ocr_boxes", lambda _im: (screen.boxes, "test"))
    qa.screen_master_gates(run)
    assert run.gates["no_os_chrome"] and run.info["screen"]["chrome_kept"] == "it stays"
    doc["chrome_crop"] = {"crop": True, "reason": "left out"}
    qa.screen_master_gates(run)
    assert not run.gates["no_os_chrome"]  # it was to be left out and is still there


def test_the_game_profile_never_goes_closer():
    assert load("gameplay").get("screen.reframe") == "off"
