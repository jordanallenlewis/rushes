"""A thumbnail style learnt from examples: measured, said in plain words with its evidence, and saved row by row."""

from __future__ import annotations

import io
import json
import tomllib

import numpy as np
import pytest
from PIL import Image

from rushes import profiles
from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.contract import RushesError
from rushes.look import thumbnails as T
from rushes.look.propose import chosen
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import manner as M
from rushes.thumbs.manner import CORNERS
from rushes.thumbs.poster import render_poster, resolve_font

from . import thumb_sets
from .programs import set_home
from .test_thumbs import _stage_ctx, ffmpeg_only
from .test_thumbs_without_face import _shots

# a test picture without a clock: the reader would take its digits for letters
NO_DIGITS = "mandelbrot=size=320x180:rate=10,trim=duration=12"
WANT = {
    "loud": {
        "position": "bottom-left",
        "font": "anton",
        "case": "upper",
        "behind": "stroke",
        "colours": "vivid",
        "warmth": "warm",
    },
    "quiet": {"position": "top-right", "font": "instrument-serif", "case": "as_written", "behind": "shade", "light": "dark"},
    "boxed": {"position": "top-left", "font": "inter", "case": "as_written", "behind": "box", "light": "bright"},
}


def nobody(_image):  # noqa: ANN001, ANN202
    return []


@pytest.fixture(scope="module")
def readings():
    return {k: {"schema": T.SCHEMA, "pictures": [T.read_picture(p, nobody) for p in thumb_sets.of(k)]} for k in thumb_sets.SETS}


@pytest.mark.parametrize("name", list(WANT))
def test_a_set_is_read_as_it_was_drawn(readings, name):
    doc = T.propose(readings[name])
    keys = chosen(doc)[0]
    got = {k: keys.get(T.KEY + k) for k in WANT[name]}
    assert got == WANT[name], (doc["summary"], readings[name])
    assert keys["thumbnails.style"] == "poster" and keys[T.KEY + "max_words"] == 2
    assert "4 of 4" in next(r["seen"] for r in doc["rows"] if r["id"] == "place")


@ffmpeg_only
def test_the_test_picture_of_a_run_has_nothing_that_reads_like_words(tmp_path):
    """The usual one, testsrc2, carries a clock whose digits are read as three words at the top left."""
    import subprocess

    for at in ("1", "6", "11"):
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", NO_DIGITS, "-ss", at, "-frames:v", "1", tmp_path / "a.png"]
        subprocess.run(cmd, check=True)
        assert T.read_picture(T.open_picture(tmp_path / "a.png"), nobody)["words"] == 0


def _face(x=0.7, h=0.4):  # noqa: ANN001, ANN202
    return lambda _im: [[x, 0.2, h * 0.45, h, 0.95]]


def test_a_person_is_seen_with_side_and_size():
    pic = thumb_sets.loud(0)
    near, far = T.read_picture(pic, _face()), T.read_picture(pic, _face(0.1, 0.12))
    assert near["person"] == "right" and far["person"] == "left"
    doc = T.propose({"schema": T.SCHEMA, "pictures": [near] * 3})
    row = next(r for r in doc["rows"] if r["id"] == "person")
    assert row["pick"] == "face" and "on the right" in row["says"] and "close" in row["says"]
    doc = T.propose({"schema": T.SCHEMA, "pictures": [T.read_picture(pic, lambda _im: None)]})
    assert not any(r["id"] == "person" for r in doc["rows"]) and any("people" in c["what"] for c in doc["cannot"])


def test_what_the_examples_do_not_share_is_asked(readings):
    mixed = {"schema": T.SCHEMA, "pictures": [readings[k]["pictures"][i] for i in (0, 1) for k in ("loud", "quiet")]}
    doc = T.propose(mixed)
    asked = {r["id"] for r in doc["rows"] if r["ask"]}
    assert {"place", "letters", "ink", "behind"} <= asked and "Not sure about" in doc["summary"]
    keys, _, left = chosen(doc)
    assert T.KEY + "font" not in keys and set(left) == asked
    assert chosen(doc, {"letters": "serif"})[0][T.KEY + "font"] == "instrument-serif"


def test_pictures_without_words_ask_for_none():
    pics = [T.read_picture(thumb_sets.scene(i, (90, 120, 80), (60, 90, 140)), nobody) for i in range(4)]
    keys = chosen(T.propose({"schema": T.SCHEMA, "pictures": pics}))[0]
    assert keys[T.KEY + "max_words"] == 0 and T.KEY + "font" not in keys


def test_every_choice_is_a_valid_setting(readings):
    base = profiles.load("talking-head")
    for reading in readings.values():
        for row in T.propose(reading)["rows"]:
            assert row["says"] and row["seen"]
            for c in row["choices"]:
                assert not profiles.value_errors(base, c["keys"]), (row["id"], c)


@pytest.mark.parametrize("name", list(WANT))
def test_a_thumbnail_made_in_a_style_reads_like_its_examples(readings, name):
    """The whole way round: read the set, make a thumbnail of another picture with it, read that."""
    keys = chosen(T.propose(readings[name]))[0]
    frame = Image.fromarray(thumb_sets.scene(50, (150, 112, 80), (84, 108, 132)))
    base = profiles.load("talking-head")
    made = T.sketch(frame, lambda k: keys.get(k, base.get(k)), "OLD *BRIDGE*")
    again = T.read_picture(np.asarray(made), nobody)
    first = readings[name]["pictures"][0]
    same = ("place", "case", "behind", "face")
    assert {k: again[k] for k in same} == {k: first[k] for k in same}
    distance = {k: sum(again[x] != r["pictures"][0][x] for x in same) for k, r in readings.items()}
    for k, was in zip(("light", "colours", "warmth"), M.measured(np.asarray(frame)), strict=True):
        level = keys.get(T.KEY + k, "as_shot")
        table = getattr(M, k.upper())
        if level != "as_shot" and M.level(was, table) != level:  # the picture went to the set's level, or well towards it
            goal = table[level][1]
            assert abs(again[k] - goal) < 0.7 * abs(was - goal), (k, was, again[k], goal)
    assert min(distance, key=lambda k: distance[k]) == name


def test_nothing_of_an_example_is_kept(readings, tmp_path):
    got = T.save(readings["loud"], name="Loud one", directory=tmp_path)
    text = (tmp_path / "loud-one.toml").read_text()
    assert [p.name for p in tmp_path.iterdir()] == ["loud-one.toml"] and got["name"] == "loud-one"
    assert not any(
        w.casefold() in (text + json.dumps(readings["loud"])).casefold() for line in thumb_sets.LINES for w in line.split()
    )
    prof = profiles.load(str(tmp_path / "loud-one.toml"))
    assert prof.get("thumbnails.poster.behind") == "stroke" and prof.get("thumbnails.style") == "poster"
    assert "4 of 4" in tomllib.loads(text)["provenance"]["thumbnails.poster.position"]
    with pytest.raises(RushesError, match="already"):
        T.save(readings["loud"], name="Loud one", directory=tmp_path)


def test_an_own_profile_takes_it_row_by_row_and_keeps_what_is_locked(readings, tmp_path, monkeypatch):
    set_home(monkeypatch, tmp_path / "home")
    mine = tmp_path / "mine.toml"
    mine.write_text(
        '# my note\ndescription = "Mine"\nextends = "builtin:talking-head"\nlocks = ["thumbnails.poster.font"]\n\n[thumbnails]\ncount = 2\n'
    )
    got = T.save(readings["loud"], into=str(mine), answers={"light": "leave", "ink": "#00ff00"})
    prof = profiles.load(str(mine))
    assert "# my note" in mine.read_text() and prof.get("thumbnails.count") == 2
    assert got["locked"] == ["thumbnails.poster.font"] and prof.get("thumbnails.poster.font") == ""
    assert prof.get("thumbnails.poster.text_color") == "#00ff00" and prof.get("thumbnails.poster.behind") == "stroke"
    assert "thumbnails.poster.light" not in got["settings"]
    with pytest.raises(RushesError, match="built-in"):
        T.save(readings["loud"], into="talking-head")


def test_only_pictures_come_in(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"no picture")
    Image.new("RGB", (200, 100)).save(tmp_path / "small.png")
    for name in ("a.jpg", "small.png", "none.png"):
        with pytest.raises(RushesError):
            T.open_picture(tmp_path / name)
    buf = io.BytesIO()
    Image.new("RGBA", (640, 360), (255, 255, 255, 0)).save(buf, "PNG")
    assert T.open_picture(buf.getvalue()).rgb.shape == (720, 1280, 3)
    for n in (0, T.MOST + 1):
        with pytest.raises(RushesError):
            T.enough(n)


def test_the_picture_beside_a_video_is_its_thumbnail(tmp_path):
    video = tmp_path / "film.mp4"
    video.write_bytes(b"")
    assert T.of_video(video) is None
    Image.fromarray(thumb_sets.loud(0)).save(tmp_path / "film.jpg")
    assert T.of_video(video) == tmp_path / "film.jpg"


def test_the_command_reads_says_and_saves(tmp_path, monkeypatch, capsys):
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    files = []
    for i, pic in enumerate(thumb_sets.of("loud", 3)):
        files.append(str(tmp_path / f"{i}.png"))
        Image.fromarray(pic).save(files[-1])
    assert main(["profile", "suggest", *files, "--thumbnails"]) == 0
    out = capsys.readouterr().out
    assert "At the bottom left" in out and "3 of 3" in out and "nothing was written" in out
    assert main(["profile", "suggest", *files, "--thumbnails", "--as", "Loud", "--answer", "case=as_written", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    saved = doc.get("data", doc)["saved"]
    assert profiles.load(saved["path"]).get("thumbnails.poster.case") == "as_written"
    assert main(["profile", "suggest", *files, "--thumbnails", "--into", saved["path"], "--answer", "case=upper"]) == 0
    assert profiles.load(saved["path"]).get("thumbnails.poster.case") == "upper"
    assert main(["profile", "suggest", str(tmp_path / "none.png"), "--thumbnails"]) != 0


def test_every_corner_has_a_place_in_the_words():
    assert set(CORNERS) <= set(T.PLACES) and render_poster and all(resolve_font(f)[1] is None for f in T.FONT.values())


def test_lines_of_an_edge_a_box_and_shapes_beside_them_are_read():
    """On busy pictures: shapes that stand in line with the words are no letters, and a box ends where it ends."""
    from PIL import ImageDraw

    for seed in range(3):
        rng = np.random.default_rng(seed)
        im = Image.fromarray(thumb_sets.scene(seed, (120, 130, 125), (170, 160, 150)))
        draw = ImageDraw.Draw(im)
        for _ in range(60):
            x, y = int(rng.integers(0, 1200)), int(rng.integers(0, 680))
            shade = int(rng.integers(20, 235))
            draw.ellipse([x, y, x + int(rng.integers(12, 90)), y + int(rng.integers(12, 90))], fill=(shade, shade, 255 - shade))
        pic = thumb_sets.write(np.asarray(im), ["PAPER", "BOATS"], "inter", 130, (120, 400), (10, 10, 10), box=(255, 122, 89))
        got = T.read_picture(pic, nobody)
        assert (got["words"], got["place"], got["behind"], got["plate"], got["ink"]) == (
            2,
            "bottom-left",
            "box",
            "#ff7a59",
            "#0a0a0a",
        )


@ffmpeg_only
@pytest.mark.parametrize("name", list(WANT))
def test_the_thumbnails_of_a_run_are_made_in_the_learnt_style(readings, name, ctx_factory, tmp_path, monkeypatch):
    """The stage itself: settings read from examples, a real frame of a recording, and the file it writes."""
    keys = chosen(T.propose(readings[name]))[0]
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **keys, **{"thumbnails.poster.text": "OLD *BRIDGE*"})
    _shots(ctx, NO_DIGITS)
    monkeypatch.setattr("rushes.thumbs.poster._ocr_reads", lambda *_args: None)
    thumbnails(ctx)
    card = read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]
    got = T.read_picture(T.open_picture(ctx.o("thumbnail_1.jpg")), nobody)
    first = readings[name]["pictures"][0]
    assert not card.get("needs_a_look"), card
    assert {k: got[k] for k in ("place", "case")} == {k: first[k] for k in ("place", "case")}
    assert card["compositor"]["behind"] == first["behind"]


@ffmpeg_only
def test_a_style_without_words_gives_pictures_alone(ctx_factory, tmp_path):
    keys = {"thumbnails.style": "poster", "thumbnails.poster.max_words": 0}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **keys)
    _shots(ctx)
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert cards and all(c["text"] == "" and c["needs_a_look_reasons"] == [] for c in cards)
    assert not any("no words" in n or "title" in n for c in cards for n in c["notices"])


@ffmpeg_only
def test_a_corner_over_the_face_gives_way_to_the_one_across(ctx_factory, tmp_path, monkeypatch):
    """The words keep their height, size and edge; only the side changes."""
    keys = {"thumbnails.style": "poster", "thumbnails.poster.position": "bottom-left", "thumbnails.poster.text": "OLD BRIDGE"}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **keys, **{"thumbnails.poster.letters": 0.2, "thumbnails.count": 1})
    _shots(ctx, NO_DIGITS, flips=False)
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _im, *_a, **_k: [[0.1, 0.5, 0.2, 0.4, 0.95]])
    thumbnails(ctx)
    card = read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]
    got = T.read_picture(T.open_picture(ctx.o("thumbnail_1.jpg")), nobody)
    assert card["text"] == "OLD BRIDGE" and got["place"] == "bottom-right", (card, got)


@ffmpeg_only
def test_a_closer_view_gives_way_before_the_corner_does(ctx_factory, tmp_path, monkeypatch):
    """The face fills the closer view; in the whole frame the corner is free, so the words keep it."""
    from rushes.stages import thumbnails as stage

    keys = {"thumbnails.style": "poster", "thumbnails.poster.position": "bottom-right", "thumbnails.poster.text": "OLD BRIDGE"}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **keys, **{"thumbnails.poster.letters": 0.2, "thumbnails.count": 1})
    _shots(ctx, NO_DIGITS, flips=False)
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _im, *_a, **_k: [[0.2, 0.6, 0.18, 0.18, 0.95]])
    made, view = stage._band_thumbnails, {"view": [0.1, 0.4, 0.4, 0.4], "headline_position": "right"}
    monkeypatch.setattr(stage, "_band_thumbnails", lambda c, rows, **k: made(c, rows=[{**r, **view} for r in rows], **k))
    thumbnails(ctx)
    card = read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]
    assert card["text"] == "OLD BRIDGE" and card["compositor"]["corner"] == "bottom-right", card
    assert card["compositor"]["crop"] == [0, 0, 320, 180], card  # all of the frame, not a closer view of the face
