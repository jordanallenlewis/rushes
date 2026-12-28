"""What people really have: small, long, transparent and animated pictures, and words that another program drew."""

from __future__ import annotations

import io
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes.cli import main
from rushes.contract import RushesError
from rushes.engines import face
from rushes.look import thumbnails as T
from rushes.look.propose import chosen
from rushes.look.read import apart, rgb_of
from rushes.thumbs.poster import BUNDLED

from . import thumb_sets, thumb_sets_other
from .programs import set_home
from .test_thumbs import ffmpeg_only
from .thumb_sets_other import jpeg

SHAPES = [(10, 40000), (100, 20000), (5000, 4), (4000, 320), (320, 1000)]


def nobody(_image):  # noqa: ANN001, ANN202
    return []


def _read(data: bytes) -> dict:
    return T.read_picture(T.open_picture(data), nobody)


def _doc(pictures: list[dict]) -> dict:
    return T.propose({"schema": T.SCHEMA, "pictures": pictures})


def _png(im: Image.Image, **more) -> bytes:  # noqa: ANN003
    buf = io.BytesIO()
    im.save(buf, more.pop("format", "PNG"), **more)
    return buf.getvalue()


def _row(doc: dict, id: str) -> dict:  # noqa: A002
    return next(r for r in doc["rows"] if r["id"] == id)


# ------------------------------------------------------------------------------------------------------------- small ones
@pytest.mark.parametrize("width", [640, 480])
@pytest.mark.parametrize("name", list(thumb_sets.SETS))
def test_a_small_picture_reads_like_the_large_one(name, width):
    draw = thumb_sets.SETS[name]
    large = [T.read_picture(draw(i), nobody) for i in range(3)]
    small = [_read(jpeg(draw(i), width)) for i in range(3)]
    keys, keys_small = (chosen(_doc(p))[0] for p in (large, small))
    same = ("max_words", "position", "case", "behind", "font")
    assert {k: keys_small[T.KEY + k] for k in same} == {k: keys[T.KEY + k] for k in same}
    assert all(p["words"] for p in small)


@pytest.mark.parametrize("name", list(thumb_sets.SETS))
def test_the_smallest_pictures_are_read_or_asked_about(name):
    """At 320 px a thin stroke is less than a pixel: a line may be missed, but nobody is told that there is none."""
    small = [_read(jpeg(thumb_sets.SETS[name](i), 320)) for i in range(3)]
    assert sum(p["words"] > 0 for p in small) >= 2 and not any(p["clear"] for p in small if not p["words"])
    assert _row(_doc(small), "words")["guess"] == "same"


def test_no_words_is_never_sure_of_an_enlarged_picture():
    pics = [thumb_sets.scene(i, (90, 120, 80), (60, 90, 140)) for i in range(3)]
    row = _row(_doc([_read(jpeg(p)) for p in pics]), "words")
    assert row["pick"] == "none" and row["sure"] == 1.0
    for width in (1200, 640, 320):
        doc = _doc([_read(jpeg(p, width)) for p in pics])
        row = _row(doc, "words")
        assert (row["ask"], row["pick"], row["guess"]) == (True, None, "none"), width
        assert T.STYLE not in chosen(doc, {r["id"]: "leave" for r in doc["rows"] if r["id"] != "words"})[0]
        assert any("small picture" in c["what"] for c in doc["cannot"])


def test_a_short_row_in_a_small_picture_is_no_proof():
    one = {**T.read_picture(thumb_sets.loud(0), nobody), "clear": False}
    assert _row(_doc([one] * 3), "words")["ask"] and not _row(_doc([{**one, "clear": True}] * 3), "words")["ask"]


# --------------------------------------------------------------------------------------- words that other programs drew
@pytest.fixture(scope="module")
def others(tmp_path_factory):  # noqa: ANN001, ANN202
    folder = tmp_path_factory.mktemp("libass")
    return {name: [thumb_sets_other.example(name, i, folder) for i in range(4)] for name in thumb_sets_other.SETS}


@ffmpeg_only
@pytest.mark.parametrize("width", [0, 640, 480, 320])
@pytest.mark.parametrize("name", list(thumb_sets_other.SETS))
def test_words_that_another_program_set_on_real_footage_are_read(others, name, width):
    want = thumb_sets_other.SETS[name]["want"]
    doc = _doc([_read(jpeg(p, width)) for p in others[name]])
    got = {id: _row(doc, id)["pick"] for id in ("place", "case", "behind", "letters", "words")}
    if width == 320 and name == "book":  # there a serif is less than a pixel: asked, and not guessed
        assert got.pop("letters") in (None, want["letters"])
        got["letters"] = want["letters"]
    assert got == {k: want[k] for k in ("place", "case", "behind", "letters")} | {"words": "same"}, doc["summary"]
    keys = chosen(doc)[0]
    assert apart(rgb_of(keys[T.KEY + "text_color"]), want["ink"]) < 6
    if "plate" in want:
        assert apart(rgb_of(keys[T.KEY + "accent"]), want["plate"]) < 6
    if width != 320:
        assert keys[T.KEY + "max_words"] == 3


@ffmpeg_only
@pytest.mark.parametrize("width", [0, 640, 480, 320])
def test_real_footage_without_words_has_none(width):
    doc = _doc([_read(jpeg(thumb_sets_other.frame(i), width)) for i in range(4)])
    assert _row(doc, "words")["guess"] == "none" and _row(doc, "words")["ask"] is bool(width)


def test_letters_in_a_slope_of_colours_are_letters():
    """Orange at the top and yellow at the bottom of every letter: common on thumbnails, and no flat colour."""
    pic = thumb_sets.scene(3, (40, 60, 90), (60, 40, 80))
    mask = Image.new("L", thumb_sets.SIZE, 0)
    ImageDraw.Draw(mask).text((60, 380), "PAPER BOATS", font=ImageFont.truetype(str(BUNDLED["anton"]), 170), fill=255)
    t = np.linspace(0, 1, 720)[:, None, None]
    slope = np.clip((t - 0.55) / 0.3, 0, 1) * np.array([0, 150, 60]) + np.array([255, 90, 30])
    on = np.asarray(mask, np.float32)[..., None] / 255
    got = _read(jpeg((pic * (1 - on) + slope * on).astype(np.uint8)))
    assert (got["words"], got["place"], got["case"]) == (2, "bottom-left", "upper")


# ----------------------------------------------------------------------------------------------- shapes, ground, 16 bits
@pytest.mark.parametrize("size", SHAPES)
def test_a_sliver_is_refused_before_it_is_scaled(size, tmp_path, capsys, monkeypatch):
    data = _png(Image.new("RGB", size, "#336699"))
    monkeypatch.setattr(Image.Image, "resize", lambda *_a, **_k: pytest.fail("it was scaled"))
    with pytest.raises(RushesError, match="too long and thin"):
        T.open_picture(data)
    file = tmp_path / "sliver.png"
    file.write_bytes(data)
    assert main(["profile", "suggest", str(file), "--thumbnails"]) != 0
    said = capsys.readouterr()
    assert "too long and thin" in said.out + said.err and "Traceback" not in said.out + said.err


@pytest.mark.parametrize("size", [(1280, 720), (720, 1280), (1000, 1000), (1280, 430), (430, 1280)])
def test_words_are_read_in_every_shape_that_is_taken(size):
    w, h = size
    pic = Image.fromarray(thumb_sets.scene(5, (40, 60, 90), (60, 40, 80))).resize(size)
    font = ImageFont.truetype(str(BUNDLED["inter"]), round(min(w / 6, h / 4)))
    ImageDraw.Draw(pic).text((round(0.05 * w), round(0.05 * h)), "GARDEN", font=font, fill="#ffffff")
    got = _read(jpeg(np.asarray(pic)))
    assert got["words"] == 1 and got["place"].startswith("top"), got


@pytest.mark.parametrize(("colour", "edge"), [("#000000", None), ("#ffffff", None), ("#d01010", None), ("#ffffff", "#000000")])
def test_words_on_a_transparent_ground_are_read_in_any_colour(colour, edge):
    im = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    font = ImageFont.truetype(str(BUNDLED["anton"]), 200)
    ImageDraw.Draw(im).text((60, 420), "PAPER BOATS", font=font, fill=colour, stroke_width=12 if edge else 0, stroke_fill=edge)
    got = _read(_png(im))
    assert got["words"] == 2 and apart(rgb_of(got["ink"]), rgb_of(colour)) < 6
    assert "light" not in got  # nobody made that ground: it is no evidence for a dark or a bright manner
    assert not {"light", "colours", "warmth"} & {r["id"] for r in _doc([got])["rows"]}


def test_a_cut_out_picture_keeps_its_own_light():
    rgba = np.dstack([thumb_sets.boxed(0), np.full((720, 1280), 255, np.uint8)])
    whole = _read(_png(Image.fromarray(rgba)))
    rgba[:, 900:, 3] = 0
    cut = _read(_png(Image.fromarray(rgba)))
    assert cut["words"] == whole["words"] and abs(cut["light"] - whole["light"]) < 4


def test_animated_and_sixteen_bit_pictures_are_read():
    first, then = Image.fromarray(thumb_sets.loud(0)), Image.fromarray(thumb_sets.scene(9, (90, 120, 80), (60, 90, 140)))
    for kind in ("PNG", "WEBP"):
        assert _read(_png(first, format=kind, save_all=True, append_images=[then], duration=200))["words"] == 2
    deep = np.asarray(first.convert("L"), np.uint16) * 257
    assert _read(_png(Image.fromarray(deep)))["words"] == 2


# ------------------------------------------------------------------------------------------------------- what is said
def test_the_real_count_of_words_is_said():
    lines = ["ONE TWO SIX", "TEN MAN OLD", "RED BUS"]
    pic = thumb_sets.write(
        thumb_sets.scene(0, (236, 120, 30), (190, 40, 40)), lines, "anton", 150, (50, 60), (255, 224, 0), stroke=10
    )
    doc = _doc([T.read_picture(pic, nobody)] * 3)
    assert _row(doc, "words")["says"] == "8 large words on the picture."
    assert chosen(doc)[0][T.KEY + "max_words"] == 6
    assert {"part": "words", "what": "8 words on one picture", "instead": "Rushes writes at most 6."} in doc["cannot"]


def test_a_coloured_edge_is_said_with_what_comes_instead():
    ground = thumb_sets.scene(0, (60, 120, 90), (40, 90, 140))
    for edge, name in (((220, 0, 0), "red"), ((0, 0, 0), None)):
        pic = thumb_sets.write(ground, ["RED EDGE"], "anton", 190, (50, 330), (255, 255, 255), stroke=12, edge=edge)
        doc = _doc([T.read_picture(pic, nobody)] * 3)
        assert _row(doc, "behind")["pick"] == "stroke"
        said = [c for c in doc["cannot"] if c["part"] == "behind"]
        assert ("red" in _row(doc, "behind")["says"] and "drawn black" in said[0]["instead"]) if name else not said


@pytest.mark.parametrize("width", [0, 640, 480])
@pytest.mark.parametrize("font", ["anton", "inter"])
def test_dark_words_with_a_light_edge_are_counted_once(font, width):
    ground = thumb_sets.scene(300, (120, 150, 170), (150, 120, 100))
    for lines, words in ((["HOW TO FIX", "A FLAT TYRE"], (5, 6)), (["COLD WATER", "SWIM"], (3, 3))):
        for ink, edge in (((15, 15, 15), (255, 255, 255)), ((255, 255, 255), (0, 0, 0))):
            got = _read(jpeg(thumb_sets.write(ground, lines, font, 130, (60, 80), ink, stroke=11, edge=edge), width))
            assert words[0] <= got["words"] <= words[1] and got["case"] == "upper", (lines, ink, got)


@ffmpeg_only
@pytest.mark.parametrize("width", [0, 640])
def test_gaps_beside_a_letter_are_no_small_letters(others, width):
    """MY FIRST WINTER on busy footage: what shines through beside the T made it look like small print."""
    assert _read(jpeg(others["headline"][2], width))["case"] == "upper"


@pytest.mark.parametrize("text", ["AVATAR WAVY", "LAVA WAVE", "TRAVEL TIPS"])
@pytest.mark.parametrize("slant", [0.0, 0.2, 0.25])
def test_slanted_letters_that_reach_over_each_other_are_letters(text, slant):
    mask = Image.new("L", thumb_sets.SIZE, 0)
    ImageDraw.Draw(mask).text((80, 300), text, font=ImageFont.truetype(str(BUNDLED["instrument-serif"]), 150), fill=255)
    mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, slant, -slant * 400, 0, 1, 0), Image.Resampling.BICUBIC)
    on = np.asarray(mask, np.float32)[..., None] / 255
    pic = thumb_sets.scene(1, (30, 40, 58), (52, 60, 74)) * (1 - on) + 255 * on
    got = T.read_picture(pic.astype(np.uint8), nobody)
    assert got["words"] and got["face"] == "serif"
    if slant < 0.25:  # further over, neighbours run into each other and are counted as one shape
        assert (got["words"], got["case"]) == (2, "upper")


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_a_damaged_note_about_the_camera_does_not_matter():
    exif = Image.Exif()
    exif[0x0112], exif[0x011A] = 6, 72.0
    good = _png(Image.fromarray(thumb_sets.loud(0)), format="JPEG", exif=exif.tobytes())
    start = good.index(b"Exif")
    for at in range(start + 6, start + 60):  # every way to damage it is a picture or a plain refusal
        for value in (0, 5, 255):
            data = good[:at] + bytes([value]) + good[at + 1 :]
            try:
                assert T.open_picture(data).rgb.shape[1] == T.SIDE
            except RushesError:
                pass


def test_sixteen_bits_with_a_transparent_grey_are_read():
    deep = np.asarray(Image.fromarray(thumb_sets.loud(0)).convert("L"), np.uint16) * 257
    got = _read(_png(Image.fromarray(deep), transparency=1))
    assert got["words"] == 2 and got["light"] < 60


@pytest.mark.skipif(sys.platform != "linux", reason="reads the memory of a process as Linux gives it")
def test_a_large_transparent_picture_is_scaled_before_it_is_filled(tmp_path):
    file = tmp_path / "large.png"
    Image.new("RGBA", (4080, 12200), (200, 30, 30, 120)).save(file, compress_level=1)
    code = (  # VmHWM is the most this program held; ru_maxrss would count what the program that started it held
        "import sys; from pathlib import Path; from rushes.look import thumbnails as T; T.open_picture(Path(sys.argv[1]));"
        "print(next(int(x.split()[1]) >> 10 for x in open('/proc/self/status') if x.startswith('VmHWM')))"
    )
    assert (
        int(
            subprocess.run(
                [sys.executable, "-c", code, str(file)], check=True, capture_output=True, text=True, cwd=tmp_path
            ).stdout
        )
        < 800
    )


# ------------------------------------------------------------------------------------------------- files and privacy
def test_what_a_file_holds_decides_and_not_its_name(tmp_path, monkeypatch, capsys):
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    (tmp_path / "photo.txt").write_bytes(jpeg(thumb_sets.loud(0)))
    (tmp_path / "no.jpg").write_bytes(b"no picture")
    (tmp_path / "plain.txt").write_text("hello")
    for name, code, said in (
        ("photo.txt", 0, "bottom left"),
        ("no.jpg", 2, "not a picture"),
        ("plain.txt", 2, "no thumbnail lies"),
    ):
        assert main(["profile", "suggest", str(tmp_path / name), "--thumbnails"]) == code
        got = capsys.readouterr()
        assert said in got.out + got.err


@ffmpeg_only
def test_nothing_of_a_picture_is_left_by_the_real_way_to_the_face_reader(tmp_path, monkeypatch):
    """With a face engine: it reads a file, which is a temporary copy, and that is gone afterwards also when it fails."""
    from rushes.thumbs import cutout

    seen = []
    clip = cutout._still_clip
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(cutout, "_still_clip", lambda src, d: (seen.append(src.is_file()), clip(src, d))[1])
    monkeypatch.setattr(face.FACE, "_engines", {})
    face.FACE.register(face.fake_engine([0.6, 0.2, 0.2, 0.4]))
    assert T.read_picture(thumb_sets.loud(0))["people"] == 1
    assert seen == [True] and not list(tmp_path.iterdir())

    def fails(_src, _d):  # noqa: ANN001, ANN202
        raise RuntimeError("stopped")

    monkeypatch.setattr(cutout, "_still_clip", fails)
    with pytest.raises(RuntimeError):
        T.read_picture(thumb_sets.loud(0))
    assert not list(tmp_path.iterdir())
