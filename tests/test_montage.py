"""rushes montage: a wall of supplied outputs that multiplies on the beat and resolves into a mark."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes import montage as M
from rushes.contract import RushesError

from .conftest import has_ffmpeg

W, H, FPS = 192, 108, 10
BAND = (0.1, 0.8, 0.8, 0.12)  # a one-line read near the bottom
REPO = Path(__file__).resolve().parents[1]


def _stills(folder: Path, n: int = 5) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        p = folder / f"out_{i}.png"
        size = (90, 160) if i == 0 else (160, 90)  # one vertical Short among landscape thumbnails
        Image.new("RGB", size, (40 + 40 * i, 200 - 30 * i, 90 + 25 * i)).save(p)
        out.append(p)
    return out


def _circle_mask(path: Path, r: int = 200) -> float:
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((256 - r, 256 - r, 256 + r, 256 + r), fill=(0, 0, 0, 255))
    im.save(path)
    a = np.asarray(im.getchannel("A")) > 127
    ys, xs = np.nonzero(a)
    return float(a[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1].mean())  # the ink's share of its bounding box


def _plan(tmp_path: Path, **kw) -> M.Plan:
    files, roots = M.collect(str(tmp_path / "src"), None)
    return M.plan(files, roots, **({"width": W, "height": H, "fps": FPS} | kw))


def test_the_layout_is_deterministic_for_a_seed(tmp_path):
    _stills(tmp_path / "src", 7)
    a = _plan(tmp_path, seed=3, max_tiles=16).as_dict()
    b = _plan(tmp_path, seed=3, max_tiles=16).as_dict()
    c = _plan(tmp_path, seed=4, max_tiles=16).as_dict()
    assert a == b
    assert a["steps"] != c["steps"]  # the seed is what places the tiles


def test_each_step_has_the_planned_tile_count(tmp_path):
    _stills(tmp_path / "src")
    p = _plan(tmp_path, max_tiles=64)
    assert [s.side for s in p.steps] == [1, 2, 4, 8]
    assert [len(s.tiles) for s in p.steps] == [1, 4, 16, 64]
    assert all(len({t.cell for t in s.tiles}) == len(s.tiles) for s in p.steps)  # one tile per cell
    assert [s.side for s in _plan(tmp_path, max_tiles=100).steps] == [1, 2, 4, 8]  # never past max_tiles
    # on a 120 bpm beat grid each step is one beat (0.5 s = 5 frames at 10 fps) from the first beat
    beat = _plan(tmp_path, max_tiles=16, bpm=120, beat0=0.2)
    assert [(s.f0, s.frames) for s in beat.steps] == [(0, 7), (7, 5), (12, 5)]
    # a cell that touches the protected read is cut back above it while at least half of it is left, else it stays
    # empty; the plan counts only the tiles that show
    guarded = _plan(tmp_path, max_tiles=16, protect=[BAND])
    assert [len(s.tiles) for s in guarded.steps] == [1, 4, 12]
    assert guarded.steps[0].tiles[0].box == pytest.approx((0, 0, 1, 0.8))
    assert {t.cell[1] for t in guarded.steps[2].tiles} == {0, 1, 2}  # the bottom row (0.75-1) is mostly read band


def test_touching_tiles_show_different_files(tmp_path):
    _stills(tmp_path / "src", 5)  # 5 files; 4 of them lined up with the grid used to give one file per column
    for n in (4, 5):
        if n == 4:
            (tmp_path / "src" / "out_4.png").rename(tmp_path / "spare.png")
        else:
            (tmp_path / "spare.png").rename(tmp_path / "src" / "out_4.png")
        p = _plan(tmp_path, max_tiles=256, protect=[BAND])
        for s in p.steps[1:]:
            at = {t.cell: t.source for t in s.tiles}
            assert not [c for c in at if at[c] in (at.get((c[0] + 1, c[1])), at.get((c[0], c[1] + 1)))], (n, s.side)
        uses = [sum(t.source == x["path"] for t in p.steps[-1].tiles) for x in p.sources]
        assert min(uses) >= 0.6 * max(uses)  # no file crowds the others out
    one = tmp_path / "one"
    _stills(one, 1)
    files, roots = M.collect(str(one), None)
    assert len(M.plan(files, roots, width=W, height=H, fps=FPS, max_tiles=16).steps[-1].tiles) == 16  # one file still fills it


def test_a_wall_too_coarse_for_the_mark_fails_the_shape_gate(tmp_path):
    _stills(tmp_path / "src")
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(im).line((40, 470, 470, 40), fill=(0, 0, 0, 255), width=70)  # a diagonal bar: hard for square cells
    im.save(tmp_path / "bar.png")
    coarse = _plan(tmp_path, max_tiles=256, mask=tmp_path / "bar.png")
    fine = _plan(tmp_path, max_tiles=4096, mask=tmp_path / "bar.png")
    assert M.gates(coarse)["montage_mark_shape"] is False
    assert M.gates(fine)["montage_mark_shape"] is True
    assert coarse.coverage["ink_inside"] < fine.coverage["ink_inside"] <= 1


def test_tiles_are_cut_from_the_frame_at_its_native_aspect(tmp_path):
    src = tmp_path / "short.png"
    im = Image.new("RGB", (90, 160), (200, 200, 200))  # a vertical Short with a square in the middle
    ImageDraw.Draw(im).rectangle((30, 65, 59, 94), fill=(0, 0, 0))
    im.save(src)
    tile = np.asarray(M._frame_of(str(src), 0.0, 96, 54))
    assert tile.shape[:2] == (54, 96)  # it fills its landscape cell
    ys, xs = np.nonzero(tile.max(axis=-1) < 60)
    w, h = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
    assert abs(w - h) <= 1 and abs(w - 32) <= 1  # the square stays square: one scale for both axes, never stretched
    assert abs((xs.min() + xs.max()) / 2 - 47.5) <= 1 and abs((ys.min() + ys.max()) / 2 - 26.5) <= 1  # cut from the middle


def test_the_mark_covers_the_mask_within_two_percent(tmp_path):
    _stills(tmp_path / "src")
    ink = _circle_mask(tmp_path / "mask.png")
    p = _plan(tmp_path, max_tiles=256, mask=tmp_path / "mask.png")
    side = p.steps[-1].side
    # the mask's ink (its empty margin left out) is fitted into the frame with an 8 % margin: 0.84 of its height, its
    # own (square) aspect in pixels
    h_n = 0.84
    w_n = h_n * H / W
    expect = ink * w_n * h_n * side * side  # ink area, in cells
    assert abs(len(p.mark) - expect) / expect <= 0.02
    assert M.gates(p)["montage_mark_coverage"] is True
    # the kept cells are the disc's: centred, within its radius
    cx = [(c + 0.5) / side for c, _ in p.mark]
    cy = [(r + 0.5) / side for _, r in p.mark]
    assert abs(np.mean(cx) - 0.5) < 0.02 and abs(np.mean(cy) - 0.5) < 0.02
    rad = h_n / 2
    assert all(math.hypot((x - 0.5) * W / H, y - 0.5) <= rad + 1.5 / side * W / H for x, y in zip(cx, cy))


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_an_svg_mark_resolves_too(tmp_path):
    svg = REPO / "docs" / "assets" / "brand" / "rushes-mark.svg"
    try:
        alpha = M.mask_alpha(svg, 256, 256)
    except RushesError as e:
        pytest.skip(f"ffmpeg without librsvg: {e}")
    assert 0.2 < float(alpha.mean()) < 0.8
    _stills(tmp_path / "src")
    p = _plan(tmp_path, max_tiles=256, mask=svg)
    assert M.gates(p)["montage_mark_coverage"] is True
    rows = {r for _, r in p.mark}
    assert max(rows) - min(rows) + 1 >= 0.75 * p.steps[-1].side  # sized by its ink, not by the SVG's empty margin


def test_no_tile_touches_the_protected_read(tmp_path):
    _stills(tmp_path / "src")
    face = (0.6, 0.1, 0.25, 0.4)
    p = _plan(tmp_path, max_tiles=64, protect=[BAND, face], mask=None)
    g = M.gates(p)
    assert g["montage_read_clear"] is True
    assert not any(M._hits(t.box, b) for s in p.steps for t in s.tiles for b in (BAND, face))
    p.steps[-1].tiles.append(M.Tile((1, 7), (1 / 8, 7 / 8, 1 / 8, 1 / 8), p.sources[0]["path"], 0.0))
    g = M.gates(p)
    assert g["montage_read_clear"] is False and g["info"]["montage_read_clear"] == [{"step": 3, "cell": [1, 7]}]


def test_a_file_from_outside_the_supplied_folder_is_refused(tmp_path):
    files = _stills(tmp_path / "src")
    outside = tmp_path / "private.png"
    Image.new("RGB", (16, 9)).save(outside)
    p = _plan(tmp_path, max_tiles=16)
    assert {s["path"] for s in p.sources} == {str(f) for f in files}
    assert all(len(s["sha256"]) == 64 for s in p.sources)
    assert M.gates(p)["montage_sources_supplied"] is True
    p.steps[-1].tiles[0].source = str(outside)  # a tile whose file is not in the manifest
    g = M.gates(p)
    assert g["montage_sources_supplied"] is False and g["info"]["montage_sources_supplied"] == [str(outside)]
    (tmp_path / "src" / "link.png").symlink_to(outside)  # a link out of the supplied folder
    with pytest.raises(RushesError, match="outside the supplied inputs"):
        _plan(tmp_path, max_tiles=16)


def test_runs_uses_the_outputs_of_the_take_s_runs(tmp_path):
    take = tmp_path / "take"
    _stills(take / "_rushes" / "promo" / "out", 2)
    _stills(take / "_rushes" / "talking-head" / "out", 1)
    (take / "raw.mp4").write_bytes(b"")  # the take's own footage is not an output
    files, roots = M.collect("runs", take)
    assert [f.relative_to(take).as_posix() for f in files] == [
        "_rushes/promo/out/out_0.png",
        "_rushes/promo/out/out_1.png",
        "_rushes/talking-head/out/out_0.png",
    ]
    assert len(roots) == 2
    (tmp_path / "empty").mkdir()
    with pytest.raises(RushesError, match="no clips or stills"):
        M.collect(str(tmp_path / "empty"), None)


def _decoded(path: Path) -> np.ndarray:
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_clip_ends_on_a_still_hold_of_the_mark(tmp_path):
    _stills(tmp_path / "src", 3)
    clip = tmp_path / "src" / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=160x90:rate={FPS}:duration=2",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
    )
    _circle_mask(tmp_path / "mask.png")
    p = _plan(tmp_path, max_tiles=1024, mask=tmp_path / "mask.png", tilt=True, protect=[BAND])
    assert any(t.at > 0 for s in p.steps for t in s.tiles if t.source == str(clip))  # a clip gives real frames of itself
    assert p.tilt_frames == 24 and p.steps[-1].frames >= 24  # the floor tilt eases in over 20-30 frames
    assert 1.0 <= p.hold_frames / FPS <= 1.5
    out = tmp_path / "montage.mp4"
    info = M.render(p, out)
    assert info["frames"] == p.frames
    assert info["gates"] == {
        "montage_read_clear": True,
        "montage_sources_supplied": True,
        "montage_mark_coverage": True,
        "montage_mark_shape": True,
        "montage_hold_still": True,
    }
    f = _decoded(out)
    assert len(f) == p.frames
    x0, y0, x1, y1 = (round(v) for v in (BAND[0] * W, BAND[1] * H, (BAND[0] + BAND[2]) * W, (BAND[1] + BAND[3]) * H))
    drawn = np.stack([np.asarray(im)[y0:y1, x0:x1] for im in M.frames(p)])  # the frames as drawn, before the codec
    assert (drawn == np.array(M.BACKGROUND, np.uint8)).all()  # no tile pixel over the read, the floor tilt included
    hold = f[p.hold_start :].astype(int)
    assert np.abs(hold - hold[0]).max() == 0  # the final hold has no picture change at all
    assert np.abs(f[p.hold_start - 1].astype(int) - f[p.steps[-1].f0].astype(int)).max() > 30  # it did resolve
    data = json.loads(out.with_suffix(".json").read_text())
    assert {s["path"] for s in data["sources"]} == {str(x) for x in sorted((tmp_path / "src").iterdir())}
    assert data["gates"]["montage_hold_still"] is True and data["hold"]["frames"] == p.hold_frames
    sheet = M.contact_sheet(p, tmp_path / "sheet.png", width=96)
    assert Image.open(sheet).size[0] > 96 * 3


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_rushes_montage_builds_a_bumper_from_the_profile(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    _stills(take / "outputs")
    _circle_mask(take / "mark.png")
    (tmp_path / "promo.toml").write_text(
        'extends = "talking-head"\n[montage]\nsource = "outputs"\nmax_tiles = 1024\nresolve_to = "mark.png"\nseed = 7\n'
    )
    out = tmp_path / "opener.mp4"
    argv = ["montage", str(take), "--profile", "promo", "--profile-path", str(tmp_path), "--set", f"render.width={W}"]
    argv += ["--set", f"render.height={H}", "--set", f"render.fps={FPS}", "--bpm", "120", "--protect", "0.8,0.05,0.15,0.3"]
    argv += ["--out", str(out), "--contact-sheet", str(tmp_path / "sheet.png"), "--json"]
    assert main(argv) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["key"] == "render.intro" and data["steps"][0] == 1 and all(data["gates"].values())
    manifest = json.loads(Path(data["manifest"]).read_text())
    assert len(manifest["protect"]) == 2  # the face box and the profile's one-line caption read
    assert manifest["seed"] == 7 and (tmp_path / "sheet.png").exists()
