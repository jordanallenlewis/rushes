"""From answers to settings: whatever one question is answered, left open or locked, the settings fit each other, they show,
and the preview is what is saved."""

from __future__ import annotations

import base64
import copy
import io

import numpy as np
import pytest
from PIL import Image

from rushes import profiles
from rushes.cli import main
from rushes.look import thumbnails as T
from rushes.serve.look import Looks
from rushes.thumbs.band import contrast_ratio, parse_hex

from . import thumb_sets
from .programs import set_home

INK, ACCENT, BEHIND = (T.KEY + k for k in ("text_color", "accent", "behind"))


def nobody(_image):  # noqa: ANN001, ANN202
    return []


@pytest.fixture(scope="module")
def readings():  # noqa: ANN202
    return {
        k: {"schema": T.SCHEMA, "pictures": [T.read_picture(p, nobody) for p in thumb_sets.of(k, 3)]} for k in thumb_sets.SETS
    }


@pytest.fixture
def own(tmp_path, monkeypatch):  # noqa: ANN001, ANN202
    """A profile of the person's own with the lines given."""
    set_home(monkeypatch, tmp_path / "home")

    def make(lines: str = "", locks: tuple[str, ...] = ()) -> str:
        file = tmp_path / "mine.toml"
        held = f"locks = {list(locks)}\n".replace("'", '"') if locks else ""
        file.write_text(f'description = "Mine"\nextends = "builtin:talking-head"\n{held}\n{lines}\n')
        return str(file)

    return make


def _settings(doc: dict, answers: dict, prof) -> dict:  # noqa: ANN001
    return {r["key"]: r["proposed"] for r in T.proposed(doc, answers, prof)[0]}


def _fit(keys: dict, prof) -> None:  # noqa: ANN001
    """The rules every outcome has to keep."""
    end = lambda k: keys.get(k, prof.get(k))  # noqa: E731
    assert not any(k.startswith(T.KEY) for k in keys) or keys.get(T.STYLE) == "poster"
    assert not profiles.value_errors(prof, keys)
    if end(BEHIND) == "box" and (box := parse_hex(str(end(ACCENT)))):
        assert contrast_ratio(box, parse_hex(end(INK))) >= 4.5, (end(INK), end(ACCENT))


@pytest.mark.parametrize("name", list(thumb_sets.SETS))
def test_every_single_answer_gives_settings_that_fit(readings, name):
    base = profiles.load("talking-head")
    doc = T.propose(readings[name])
    for row in doc["rows"]:
        for answer in [c["id"] for c in row["choices"]] + ["leave"] + (["#00ff00", "#101010"] if row.get("custom") else []):
            if row["id"] == "accent" and answer.startswith("#"):
                continue  # see test_a_colour_the_person_names_is_kept
            _fit(_settings(doc, {row["id"]: answer}, base), base)


@pytest.mark.parametrize("name", list(thumb_sets.SETS))
def test_every_question_left_open_still_shows_the_rest(readings, name):
    base = profiles.load("talking-head")
    whole = T.propose(readings[name])
    for i, row in enumerate(whole["rows"]):
        doc = copy.deepcopy(whole)
        doc["rows"][i] |= {"ask": True, "pick": None}
        rows, _held, left = T.proposed(doc, {}, base)
        keys = {r["key"]: r["proposed"] for r in rows}
        assert left == [row["id"]] and T.shows(rows, base)
        _fit(keys, base)
    every = {r["id"]: "leave" for r in whole["rows"]}
    rows, _held, left = T.proposed(whole, every, base)
    assert rows == [] and not T.shows(rows, base) and left == []


def test_words_on_some_pictures_only_still_change_the_kind_of_thumbnail(readings, tmp_path, monkeypatch):
    set_home(monkeypatch, tmp_path / "home")
    plain = [T.read_picture(thumb_sets.scene(i, (90, 120, 80), (60, 90, 140)), nobody) for i in range(2)]
    mixed = {"schema": T.SCHEMA, "pictures": readings["loud"]["pictures"] + plain}
    assert next(r for r in T.propose(mixed)["rows"] if r["id"] == "words")["ask"]
    for i, answers in enumerate(({}, {"words": "leave"})):
        got = T.save(mixed, name=f"mixed {i}", answers=answers, directory=tmp_path)
        prof = profiles.load(got["path"])
        assert prof.get(T.STYLE) == "poster" and got["shows"] and prof.get(T.KEY + "font") == "anton"
        assert prof.get(T.KEY + "max_words") == 3  # that stays the base's


def test_one_changed_colour_changes_all_the_words(readings):
    base = profiles.load("talking-head")
    keys = _settings(T.propose(readings["loud"]), {"ink": "#00ff00"}, base)
    assert keys[INK] == keys[ACCENT] == "#00ff00"
    keys = _settings(T.propose(readings["loud"]), {"ink": "#00FF00", "accent": "#ff00ff"}, base)
    assert (keys[INK], keys[ACCENT]) == ("#00ff00", "#ff00ff")


def test_a_box_gets_a_colour_of_its_own(readings):
    base = profiles.load("talking-head")
    loud, boxed = T.propose(readings["loud"]), T.propose(readings["boxed"])
    keys = _settings(loud, {"behind": "box"}, base)
    assert keys[INK].startswith("#ffe0") and keys[ACCENT] == "#000000"
    assert _settings(loud, {"behind": "box", "ink": "#000080"}, base)[ACCENT] == "#ffffff"
    assert _settings(boxed, {}, base)[ACCENT] == "#ffffff"  # as measured
    assert _settings(boxed, {"ink": "white"}, base)[ACCENT] == "#000000"  # white words cannot stay on the white box
    keys = _settings(boxed, {"behind": "stroke"}, base)
    assert keys[ACCENT] == keys[INK] == "#0a0a0a"  # words that stood on a box had one colour


def test_a_colour_the_person_names_is_kept(readings):
    base = profiles.load("talking-head")
    keys = _settings(T.propose(readings["loud"]), {"behind": "box", "accent": "#ffee00"}, base)
    assert keys[ACCENT] == "#ffee00"  # the painter then moves the words until they can be read


def test_the_box_an_own_profile_has_keeps_its_colour(readings, own):
    prof = profiles.load(own('[thumbnails.poster]\nbehind = "box"\naccent = "#102040"'))
    doc = T.propose(readings["loud"])
    keys = _settings(doc, {"behind": "leave"}, prof)
    assert ACCENT not in keys and keys[INK].startswith("#ffe0")
    prof = profiles.load(own('[thumbnails.poster]\nbehind = "box"\naccent = "#ffee00"'))
    assert _settings(doc, {"behind": "leave"}, prof)[ACCENT] == "#000000"  # yellow words could not be read on it


@pytest.mark.parametrize("locked", ["text_color", "behind", "accent", "font", "max_words"])
def test_what_is_locked_stays_and_the_rest_fits_to_it(readings, own, locked):
    prof = profiles.load(
        own('[thumbnails.poster]\ntext_color = "#0000a0"\nbehind = "box"\naccent = "#ffffff"', (T.KEY + locked,))
    )
    for name in thumb_sets.SETS:
        rows, held, _left = T.proposed(T.propose(readings[name]), {}, prof)
        keys = {r["key"]: r["proposed"] for r in rows}
        assert T.KEY + locked not in keys and all(r["key"] == T.KEY + locked for r in held)
        if locked == "text_color" and name == "loud":
            assert keys[ACCENT] == "#0000a0" and [r["title"] for r in held] == ["Colour of the words"]
        if locked not in ("accent",):
            _fit(keys, prof)


def test_a_locked_kind_of_thumbnail_is_said(readings, own, capsys, monkeypatch, tmp_path):
    mine = own('[thumbnails]\nstyle = "band"', (T.STYLE,))
    got = T.save(readings["loud"], into=mine)
    assert not got["shows"] and got["locked"] == [T.STYLE] and got["locked_titles"] == ["Kind of thumbnail"]
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    Image.fromarray(thumb_sets.loud(0)).save(tmp_path / "a.png")
    assert main(["profile", "suggest", str(tmp_path / "a.png"), "--thumbnails", "--into", mine]) == 0
    out = capsys.readouterr().out
    assert "because you locked them: thumbnails.style" in out and "nothing of this shows" in out


def test_the_preview_shows_what_is_saved_locks_and_all(readings, own, monkeypatch):
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    asked = []
    monkeypatch.setattr(T, "sketch", lambda _pic, get, **_k: (asked.append(get), Image.new("RGB", (8, 8)))[1])
    looks = Looks()
    looks._keep("a", readings["loud"])
    mine = own('[thumbnails.poster]\nfont = "inter"\ntext_color = "#0000a0"', (T.KEY + "font", T.KEY + "text_color"))
    answers = {"behind": "box", "case": "leave"}
    got = looks.picture("a", mine, answers, [])
    assert got["locked"] == ["Letters", "Colour of the words"] and got["shows"] is True
    seen = {
        k: asked[0](T.KEY + k) for k in ("font", "text_color", "accent", "behind", "case", "position", "letters", "max_words")
    }
    saved = looks.save("a", "", mine, answers, into=mine)
    prof = profiles.load(mine)
    assert seen == {k: prof.get(T.KEY + k) for k in seen} and seen["font"] == "inter" and seen["accent"] == "#ffffff"
    assert saved["locked_titles"] == got["locked"]


@pytest.mark.parametrize(
    "answers", [{}, {"ink": "#00ff00"}, {"behind": "box"}, {"behind": "box", "ink": "white"}, {"behind": "shade"}]
)
def test_the_words_are_painted_in_one_colour(readings, answers, monkeypatch):
    """Looked at in the picture itself: the accent word has the colour of the other one, and both stand out."""
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    base = profiles.load("talking-head")
    keys = _settings(T.propose(readings["loud"]), answers, base)
    still = Image.fromarray(thumb_sets.scene(50, (150, 112, 80), (84, 108, 132)))
    got = T.read_picture(np.asarray(T.sketch(still, lambda k: keys.get(k, base.get(k)), "OLD *BRIDGE*")), nobody)
    assert got["words"] == 2 and got["second"] == ""
    want = parse_hex(keys[INK])
    assert max(abs(a - b) for a, b in zip(parse_hex(got["ink"]), want, strict=True)) <= 6
    assert got["behind"] == keys[BEHIND]


def test_a_font_of_the_profile_shows_in_the_preview(readings, own, monkeypatch):
    """The thumbnails stage takes the brand's font when the poster names none; so does the preview."""
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    used = []
    from rushes.thumbs import poster

    real = poster.resolve_font
    monkeypatch.setattr(poster, "resolve_font", lambda *a, **k: (used.append(a[0]), real(*a, **k))[1])
    prof = profiles.load(own())
    keys = {"brand_values.font": "abril-fatface"} | _settings(T.propose(readings["loud"]), {"letters": "leave"}, prof)
    T.sketch(Image.new("RGB", (640, 360), "#445566"), lambda k: keys.get(k, prof.get(k)))
    assert used[0] == "abril-fatface"


def test_pictures_without_words_leave_the_colours_of_an_own_box(own):
    plain = {
        "schema": T.SCHEMA,
        "pictures": [T.read_picture(thumb_sets.scene(i, (90, 120, 80), (60, 90, 140)), nobody) for i in range(3)],
    }
    mine = own('[thumbnails]\nstyle = "poster"\n[thumbnails.poster]\nbehind = "box"\naccent = "#ffee00"')
    for answers in ({}, {"words": "leave"}):
        got = T.save(plain, into=mine, answers=answers)
        assert ACCENT not in got["settings"] and profiles.load(mine).get(ACCENT) == "#ffee00"


def test_a_colour_that_is_to_be_left_is_left(readings, own):
    mixed = {"schema": T.SCHEMA, "pictures": readings["loud"]["pictures"] + readings["boxed"]["pictures"][:1]}
    prof = profiles.load(own('[thumbnails.poster]\naccent = "#102040"'))
    assert ACCENT not in _settings(T.propose(mixed), {"behind": "box", "accent": "leave"}, prof)
    assert _settings(T.propose(mixed), {"behind": "box"}, prof)[ACCENT] == "#000000"


def test_a_locked_poster_is_not_switched_on_alone(readings, own):
    mine = own("", ("thumbnails.poster",))
    before = profiles.load(mine).get(T.STYLE)
    got = T.save(readings["loud"], into=mine)
    assert got["settings"] == {} and not got["shows"] and profiles.load(mine).get(T.STYLE) == before != "poster"


def test_the_preview_has_the_line_and_the_shape_of_the_profile(own, monkeypatch):
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    from rushes.thumbs import poster

    asked = []
    real = poster.render_poster
    monkeypatch.setattr(poster, "render_poster", lambda *a, **k: (asked.append(a), real(*a, **k))[1])
    prof = profiles.load(own('[thumbnails]\nwidth = 1080\nheight = 1920\n[thumbnails.poster]\ntext = "MY *LINE*"\nmax_words = 0'))
    made = T.sketch(Image.new("RGB", (640, 360), "#445566"), prof.get)
    assert made.size == (720, 1280) and asked[0][2] == ["MY", "LINE"]


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1080, 1920), (1080, 1080)])
def test_the_preview_keeps_the_person_in_every_shape(readings, own, monkeypatch, width, height):
    still = np.full((720, 1280, 3), 90, np.uint8)
    still[200:420, 100:280] = (230, 20, 20)

    def red(im):  # noqa: ANN001, ANN202
        a = np.asarray(im.convert("RGB"), np.int16)
        ys, xs = np.nonzero((a[..., 0] > 200) & (a[..., 1] < 60))
        w, h = im.size
        return [[xs.min() / w, ys.min() / h, np.ptp(xs) / w, np.ptp(ys) / h, 0.95]] if len(xs) else []

    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", red)
    buf = io.BytesIO()
    Image.fromarray(still).save(buf, "PNG")
    looks = Looks()
    looks._keep("a", readings["quiet"])
    mine = own(f"[thumbnails]\nwidth = {width}\nheight = {height}")
    got = looks.picture("a", mine, {"light": "leave", "colours": "leave", "warmth": "leave"}, [], buf.getvalue())["picture"]
    made = Image.open(io.BytesIO(base64.b64decode(got.split(",")[1])))
    assert abs(made.width / made.height - width / height) < 0.01
    assert red(made)[0][2] * made.width > 40


def test_a_lock_that_agrees_does_not_hold_the_style_back(own):
    plain = {
        "schema": T.SCHEMA,
        "pictures": [T.read_picture(thumb_sets.scene(i, (90, 120, 80), (60, 90, 140)), nobody) for i in range(3)],
    }
    mine = own("[thumbnails.poster]\nmax_words = 0", (T.KEY + "max_words",))
    answers = {r["id"]: "leave" for r in T.propose(plain)["rows"]} | {"words": "none"}
    got = T.save(plain, into=mine, answers=answers)
    assert got["settings"] == {T.STYLE: "poster"} and got["shows"] and got["locked"] == []


def test_a_line_of_spaces_is_no_line(monkeypatch):
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", nobody)
    base = profiles.load("talking-head")
    still = Image.new("RGB", (640, 360), "#445566")
    with_, without = (T.sketch(still, lambda k, t=t: t if k == T.KEY + "text" else base.get(k)) for t in ("  ", ""))
    assert np.array_equal(np.asarray(with_), np.asarray(without))
