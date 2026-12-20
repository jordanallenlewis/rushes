"""What a screen reframe shows (#468, #484): a crop of flat, empty canvas is refused at planning time."""

from __future__ import annotations

from PIL import Image, ImageDraw

from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.screen import MIN_FILL, content_fill
from rushes.stages import moves as moves_stage


def page(rows: range) -> Image.Image:
    """A page with lines of text on the rows ``rows``; blank everywhere else."""
    im = Image.new("RGB", (960, 540), (250, 250, 250))
    draw = ImageDraw.Draw(im)
    for y in rows:
        for x in range(40, 900, 60):
            draw.rectangle((x, y, x + 40, y + 1), fill=(30, 30, 30))
    return im


def top_third_page() -> Image.Image:
    return page(range(20, 170, 14))


def _plan(tmp_path, monkeypatch, frames, content: list[int], seconds: float = 28.0):  # noqa: ANN001, ANN202
    """screen_plan over one screen piece; ``frames`` is the page, or a function of the source time giving it."""
    source = tmp_path / "screen.mkv"
    source.touch()
    at = frames if callable(frames) else lambda _t: frames
    monkeypatch.setattr(moves_stage, "_decode_screen_frame", lambda _p, t, *_a: at(t).copy())
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _frame: ([], "heuristic"))
    monkeypatch.setattr(moves_stage, "median_chrome_bounds", lambda _f, _b: {"content": content, "detected": True})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("screen-tutorial", overrides=["camoverlay.enabled=false"]))
    n = round(seconds * 30)
    edl = {"pieces": [{"src0": 0.0, "src1": seconds, "out0": 0.0, "out1": seconds, "f0": 0, "f1": n, "rush": "main"}]}
    return moves_stage.screen_plan(
        ctx,
        {"main": str(source), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        [],
        1.0,
        (3840, 2160),
        30.0,
    )


def _crop(m: dict, size: tuple[int, int], end: int) -> list[int]:
    s, (cx, cy) = float(m["scale1"] if end else m["scale0"]), m["centre"][end]
    w, h = size[0] / s, size[1] / s
    return [round(cx * size[0] - w / 2), round(cy * size[1] - h / 2), round(w), round(h)]


def test_fill_counts_the_non_flat_share_of_a_crop():
    im = top_third_page()
    assert content_fill(im, [0, 0, 960, 180]) > 0.1
    assert content_fill(im, [0, 220, 600, 320]) < MIN_FILL


def test_a_flat_crop_is_refused_at_planning_time(tmp_path, monkeypatch):
    """#468: the chrome vote takes the text band for a toolbar, so the content rect left is the blank lower area; the
    selector's 1.6x crop there is refused and the whole page shows instead."""
    im = top_third_page()
    doc, moves, _screen = _plan(tmp_path, monkeypatch, im, [0, 200, 960, 340])
    for m in moves:
        for end in (0, 1):
            assert content_fill(im, _crop(m, im.size, end)) >= MIN_FILL, m
    assert any("flat" in str(r.get("reason")) for r in doc["rejected"])


def _picks(monkeypatch) -> None:  # noqa: ANN001
    """The selector holds a lower view first, then offers the top one; the held view always scores as fine."""
    picks = iter(
        [
            {"region": [180, 202, 600, 338], "centre": [0.5, 0.6875], "zoom": 1.6, "score": 40.0},
            {"region": [180, 0, 600, 338], "centre": [0.5, 0.3125], "zoom": 1.6, "score": 12.0},
        ]
    )
    extra = {"line_px": None, "ocr_words": 0, "text_height_share": 0.014, "text_height_method": "edge",
             "readability_limited": False, "warning": None}  # fmt: skip
    monkeypatch.setattr(moves_stage, "select_readable_region", lambda *_a, **_k: next(picks) | extra)
    monkeypatch.setattr(moves_stage, "score_salient_region", lambda *_a, **_k: 30.0)


def test_a_held_view_that_goes_blank_gives_way(tmp_path, monkeypatch):
    full = page(range(20, 520, 14))
    _picks(monkeypatch)
    _doc, moves, _screen = _plan(tmp_path, monkeypatch, full, [0, 0, 960, 540], seconds=6.0)
    assert moves[-1]["centre"][-1] == [0.5, 0.6875]  # a page that stays full keeps the held view
    _picks(monkeypatch)
    sparse = top_third_page()
    _doc, moves, _screen = _plan(tmp_path, monkeypatch, lambda t: full if t < 4.0 else sparse, [0, 0, 960, 540], 6.0)
    assert moves[-1]["centre"][-1] == [0.5, 0.3125]  # its area went blank: the top view takes over
