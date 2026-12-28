"""Default picture type and missing-glyph fallback, independent of optional card engines."""

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import ImageFont

from rushes.captions_place import font_file, text_measurer
from rushes.engines import graphics_cinetic as cinetic
from rushes.engines.graphics import GraphicsReq, prepare_project
from rushes.fonts import BOLD, INTER_DIR, MEDIUM, REGULAR, covering_font, supports
from rushes.render.compose import ass_filter
from rushes.stages import chapterstrip
from rushes.stages.captions import build_subs
from rushes.stages.render import burn_fontsdir, caption_fontsdir
from rushes.templates import resolve

from .conftest import has_ffmpeg
from .test_caption_box_fit import CAP, H, W, _words


def _subs(text, brand, **kwargs):
    return build_subs([_words(text)], {"captions": CAP | kwargs, "brand": brand}, W, H)


def test_no_system_fonts_needed(monkeypatch, tmp_path, request):
    monkeypatch.setattr(shutil, "which", lambda _: None)
    font_file.cache_clear()
    request.addfinalizer(font_file.cache_clear)
    assert caption_fontsdir(SimpleNamespace(p={}.get)) == str(INTER_DIR)
    for bold, path in [(False, REGULAR), (True, BOLD)]:
        style = _subs("Hello", {}, bold=bold).styles["Cap"]
        assert style.fontname == "Inter"
        assert font_file(style.fontname, style.bold) == str(path)
        assert ImageFont.truetype(str(path), 24).getname() == ("Inter", "Bold" if bold else "Regular")
    assert cinetic.find_font({}) == str(MEDIUM)
    assert Path(chapterstrip._font(32).path) == REGULAR
    req = GraphicsReq(resolve("stat-card/clean"), {}, 3.0, 30, 576, 260)
    project = tmp_path / "project"
    prepare_project(req, project)
    css = (project / "fonts.css").read_text()
    for path in (REGULAR, BOLD):
        assert f"rushes-{path.name}" in css
        assert (project / "fonts" / f"rushes-{path.name}").read_bytes() == path.read_bytes()


def test_explicit_family_and_brand_folder_win(tmp_path):
    path = tmp_path / "brand.ttf"
    shutil.copyfile(INTER_DIR.parent / "Anton-Regular.ttf", path)
    brand = {"font": "Anton", "font_dir": str(tmp_path)}
    ctx = SimpleNamespace(p={"brand_values.font_dir": str(tmp_path)}.get)
    assert caption_fontsdir(ctx) == str(tmp_path)
    assert _subs("Hello", brand).styles["Cap"].fontname == "Anton"
    assert _subs("Hello", {}, font="Custom").styles["Cap"].fontname == "Custom"
    assert font_file("Anton", False, str(tmp_path)) == str(path)
    assert cinetic.find_font(brand) == str(path)
    # Even an explicit version of Inter takes precedence over the package.
    shutil.copyfile(BOLD, tmp_path / BOLD.name)
    assert font_file("Inter", True, str(tmp_path)) == str(tmp_path / BOLD.name)


def test_stat_hierarchy():
    layout = cinetic.plan(cinetic.Brief("stat-card", "42%", subtitle="Less time"), 576, 260)
    assert layout.title_px > 3 * layout.second_px
    assert layout.second_px >= 30
    assert layout.title_y < layout.second_y
    assert layout.stroke_y == 0


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_other_scripts_use_a_system_font(tmp_path):
    text = "Բարեւ աշխարհ"
    assert not supports(BOLD, text[0])
    if covering_font(BOLD, text) == BOLD:
        pytest.skip("no Armenian font on this machine")
    ass = tmp_path / "caption.ass"
    subs = _subs(text, {})
    subs.events[0].start, subs.events[0].end = 0, 2000
    subs.save(str(ass))
    result = subprocess.run(
        [
            "ffmpeg",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=1920x1080",
            "-ss",
            "0.5",
            "-vf",
            ass_filter(ass, str(INTER_DIR)),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    assert b"failed to find any fallback" not in result.stderr.lower()
    _, xs = np.nonzero(np.frombuffer(result.stdout, np.uint8).reshape(H, W) > 128)
    assert xs.size > 500
    measure = text_measurer("Inter", True)
    assert measure is not None
    assert abs(int(xs.max() - xs.min() + 1) - measure(text, 54)) <= 12


def _fake_kinetic():
    """The parts of the Cinetic scripts ``_fit`` uses, measured with Pillow. Its ``title`` refuses the face, as the real
    one does for a heavy or narrow display face (Anton, Bebas Neue)."""

    def shape(path, value):
        def width(size):
            return ImageFont.truetype(path, size).getlength(value)

        def place(size, x, y, *, align, center_ink):
            half = (width(size) / 2, size / 2)
            ink = (x - half[0], y - half[1], x + half[0], y + half[1])
            fits = lambda box: ink[0] >= box[0] and ink[1] >= box[1] and ink[2] <= box[2] and ink[3] <= box[3]  # noqa: E731
            return SimpleNamespace(drawn=(path, value, size), fits=fits)

        return SimpleNamespace(width=width, place=place)

    def title(*_a, **_k):
        raise ValueError("Anton looks heavy or narrow at this setting")

    return SimpleNamespace(lt=SimpleNamespace(shape=shape), title=title, Phrase=lambda run: run.drawn)


def test_long_stat_label_respects_the_template_minimum():
    req = GraphicsReq(resolve("stat-card/clean"), {"title": "42%", "scale": 1.0}, 3, 30, 576, 260)
    brief = cinetic.brief_from_request(req, {})
    assert brief.min_px == 30
    label = "W" * 32
    layout = cinetic.plan(brief, 576, 260)
    path, shown, size = cinetic._fit(
        _fake_kinetic(), str(REGULAR), label, 36, 576, 260, layout.second_y, layout.band, brief.min_px
    )
    assert shown.endswith("…") and size >= brief.min_px
    assert ImageFont.truetype(path, size).getlength(shown) <= layout.band[2] - layout.band[0]


def test_a_heavy_brand_face_still_draws_its_card():
    """A brand face the Cinetic guide calls too heavy or narrow used to stop the run as "does not fit"."""
    req = GraphicsReq(resolve("stat-card/clean"), {"title": "IGNITION", "scale": 1.0}, 3, 30, 576, 260)
    layout = cinetic.plan(cinetic.brief_from_request(req, {}), 576, 260)
    _, shown, size = cinetic._fit(
        _fake_kinetic(), str(MEDIUM), "IGNITION", layout.title_px, 576, 260, layout.title_y, layout.band
    )
    assert shown == "IGNITION" and size > 40


@pytest.mark.parametrize("text", ["Zażółć gęślą jaźń", "Işığı söndür", "Привет мир", "Καλημέρα κόσμε", "Tiếng Việt"])
def test_one_face_draws_the_whole_caption(text):
    assert all(supports(face, c) for face in (REGULAR, MEDIUM, BOLD) for c in text if c != " ")
    assert covering_font(BOLD, text) == BOLD


def test_a_character_no_font_has_never_stops_a_run(monkeypatch):
    monkeypatch.setattr("rushes.fonts._candidates", lambda *_a: ())
    covering_font.cache_clear()
    try:
        assert covering_font(BOLD, "Done \U000f0000") == BOLD
    finally:
        covering_font.cache_clear()


def test_card_title_face_is_one_cinetic_takes():
    """Cinetic refuses faces heavier than 550, so card titles use Medium. Read the weight the file itself states."""
    data = Path(cinetic.find_font({})).read_bytes()
    entries = (data[12 + 16 * i : 28 + 16 * i] for i in range(int.from_bytes(data[4:6], "big")))
    os2 = next(int.from_bytes(e[8:12], "big") for e in entries if e[:4] == b"OS/2")
    assert int.from_bytes(data[os2 + 4 : os2 + 6], "big") == 500


def test_burn_in_includes_brand_and_bundled_inter(ctx_factory, tmp_path):
    brand = tmp_path / "brand"
    brand.mkdir()
    shutil.copyfile(INTER_DIR.parent / "Anton-Regular.ttf", brand / "brand.ttf")
    ctx = ctx_factory(**{"brand_values.font_dir": str(brand)})
    folder = Path(burn_fontsdir(ctx))
    assert (folder / "brand.ttf").read_bytes() == (brand / "brand.ttf").read_bytes()
    for face in (REGULAR, BOLD):
        assert (folder / face.name).read_bytes() == face.read_bytes()
    assert list(brand.iterdir()) == [brand / "brand.ttf"]
