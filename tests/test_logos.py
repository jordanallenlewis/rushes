"""A logo of the user's own beside the speaker when its name is first said (graphics.logos, #566)."""

from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes import logos as LG
from rushes import overlays, profile_history, profiles
from rushes.artifacts import read_artifact
from rushes.caption_band import reserved
from rushes.pipeline import load_stages

from .conftest import has_ffmpeg
from .test_graphics import _ctx

FACE = [0.38, 0.12, 0.2, 0.36]
SAID = "today the tern desk meets harbour paint and the tern desk is quicker than harbour paint".split()
NAMES = {"Tern Desk": {"file": "tern.png"}, "Harbour Paint": {"file": "paint.png", "aliases": ["the paint app"]}}


def draw(path, colour=(20, 30, 40, 255), size=(400, 200), note="We make it."):
    im = Image.new("RGBA", size)
    ImageDraw.Draw(im).ellipse((20, 20, size[0] - 20, size[1] - 20), fill=colour)
    im.save(path)
    if note:
        path.with_name(path.stem + ".licence.txt").write_text(note, encoding="utf-8")
    return path


@pytest.fixture
def show(ctx_factory, tmp_path):
    folder = tmp_path / "logos"
    folder.mkdir()
    draw(folder / "tern.png")
    draw(folder / "paint.png", (250, 250, 250, 255), (300, 300))

    def run(logos, said=SAID, faces=(FACE,), step=1.0, runtime=20.0, extends="base", **keys):
        words = [{"i": k, "w": w, "t0": 1 + k * step, "t1": 1.4 + k * step} for k, w in enumerate(said)]
        cfg = {"extends": extends, "graphics.enabled": True, "graphics.logos": logos, "graphics.logo_dir": "logos"}
        if extends == "base":
            cfg.update({"render.width": 1280, "render.height": 720})
        path = tmp_path / "show.toml"
        path.write_text(profile_history.dumps(cfg | keys, []), encoding="utf-8")
        face = list(faces[0]) if faces else None
        ctx = _ctx(ctx_factory, runtime=runtime, words=words, face=face)
        ctx.profile = profiles.load(str(path))
        ctx.stage = "graphics"
        load_stages()["graphics"].fn(ctx)
        ctx.stage = None
        return ctx, read_artifact(ctx.w("graphics.json"), "graphics")

    run.folder = folder
    return run


def corners(box):
    x, y, w, h = (box[k] for k in "xywh")
    return x, y, x + w, y + h


def apart(a, b):
    return a[2] <= b[0] + 1e-6 or b[2] <= a[0] + 1e-6 or a[3] <= b[1] + 1e-6 or b[3] <= a[1] + 1e-6


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_first_mention_can_be_an_alias(show):
    _, doc = show(NAMES, said="I use the paint app and Tern Desk then Harbour Paint".split(), step=0.4)
    assert [(r["name"], r["phrase"], r["out0"]) for r in doc["logos"]["shown"]] == [
        ("Harbour Paint", "the paint app", 1.8),
        ("Tern Desk", "Tern Desk", 3.4),
    ]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("step", [0.4, 1.2, 2.1])
def test_minimum_hold_lasts_36_frames_at_30_fps(show, step):
    _, doc = show(NAMES, said="Today in Tern Desk".split(), step=step, **{"graphics.logo_hold": 1.2})
    assert [(r["out0"], r["frames"]) for r in doc["logos"]["shown"]] == [(pytest.approx(1 + 2 * step), 36)]


def test_less_than_the_minimum_at_the_end_still_skips_the_logo(show):
    _, doc = show({"Tern Desk": NAMES["Tern Desk"]}, said=["Tern", "Desk"], step=0.4, runtime=2.16)
    assert not doc["logos"]["shown"] and "ends" in doc["logos"]["skipped"][0]["reason"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize(
    ("extends", "faces", "keys"),
    [
        ("base", (), {"graphics.credit": {"text": "Images by Ocean Studio", "place": "top", "when": "always"}}),
        ("short-vertical", ([0.35, 0.15, 0.30, 0.21],), {}),
        ("short-vertical", (), {}),
        ("short-vertical", (), {"graphics.credit": {"text": "Images by Ocean Studio", "place": "top", "when": "always"}}),
        ("base", (), {"qa.overlay_margin": 0.13}),
    ],
)
def test_the_logo_passes_the_overlay_checks(show, extends, faces, keys):
    from rushes.stages.qa import overlay_gates

    ctx, doc = show(NAMES, said="Today I use Harbour Paint".split(), step=0.4, extends=extends, faces=faces, **keys)
    assert [r["name"] for r in doc["logos"]["shown"]] == ["Harbour Paint"]
    if extends == "short-vertical":
        assert doc["logos"]["shown"][0]["box"]["y"] * 1920 >= 150
    if "graphics.credit" in keys:
        assert doc["credit"]["shown"]
    gates, info = overlay_gates(
        overlays.load(ctx),
        [],
        ctx.p("render.width"),
        ctx.p("render.height"),
        ctx.p("qa.overlay_margin"),
        list(ctx.profile.platforms.values()),
    )
    assert all(gates.values()), info


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("faces", [([0.42, 0.62, 0.16, 0.3],), (FACE,), ([0.05, 0.1, 0.25, 0.4],), ([0.7, 0.1, 0.25, 0.4],), ()])
def test_two_products_show_each_logo_once_clear_of_face_and_captions(show, faces):
    ctx, doc = show(NAMES, faces=faces, **{"captions.subtitles": "on"})
    rows = doc["logos"]["shown"]
    assert [(r["name"], r["out0"]) for r in rows] == [("Tern Desk", 3.0), ("Harbour Paint", 6.0)]
    assert not doc["logos"]["skipped"] and all(r["licence"] == "We make it." for r in rows)
    band = reserved(ctx)
    on = {o["id"]: o for o in overlays.load(ctx) if o["kind"] == LG.KIND}
    assert len(on) == 2
    for r in rows:
        x0, y0, x1, y1 = corners(r["box"])
        assert band is not None and not band.hits((x0, y0, x1 - x0, y1 - y0))
        assert x0 >= 0.039 and y0 >= 0.059 and x1 <= 0.961 and y1 <= 0.941
        assert all(apart((x0, y0, x1, y1), (f[0], f[1], f[0] + f[2], f[1] + f[3])) for f in faces)
        assert on[r["id"]]["out1"] == r["out1"] == pytest.approx(r["out0"] + 3.0)  # it leaves again
    if faces and faces[0][1] < 0.3:  # beside the face, at its height
        face, box = faces[0], rows[0]["box"]
        assert abs(box["y"] + box["h"] / 2 - face[1] - face[3] / 2) < 0.05


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_clip_comes_in_stands_and_leaves(show):
    _, doc = show(NAMES)
    r = doc["logos"]["shown"][0]
    w, h = round(r["box"]["w"] * 1280), round(r["box"]["h"] * 720)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", r["clip"], "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True, check=True
    ).stdout
    alpha = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 4)[:, h // 2, w // 2, 3].astype(int)
    assert len(alpha) == r["frames"] and alpha[0] < 120 and alpha[-1] < 120 and set(alpha[12:-10]) == {255}
    assert all(np.diff(alpha[:9]) >= 0) and all(np.diff(alpha[-6:]) <= 0)


def test_nothing_registered_nothing_shown(show):
    ctx, doc = show({})
    assert "logos" not in doc and not overlays.load(ctx)


def test_a_logo_whose_name_is_not_said_is_not_shown(show):
    ctx, doc = show({"Gull Notes": {"file": "tern.png"}})
    assert doc["logos"]["shown"] == [] and "not said" in doc["logos"]["skipped"][0]["reason"] and not overlays.load(ctx)


def test_nothing_shows_while_cards_are_off(show):
    ctx, doc = show(NAMES, **{"graphics.enabled": False})
    assert "logos" not in doc and not overlays.load(ctx)


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        (None, "", "has no licence note"),
        ("bare.licence.txt", "  ", "is empty"),
        ("bare.licence.json", '{"licence": "CC-BY-NC-4.0", "source": "x"}', "non-commercial"),
        ("bare.licence.json", '{"licence": "written permission", "source": "x"}', "without its terms"),
        ("bare.licence.json", "nonsense", "cannot be read"),
    ],
)
def test_a_logo_without_a_note_is_not_shown_and_the_run_says_so(show, name, content, why):
    draw(show.folder / "bare.png", note="")
    if name:
        (show.folder / name).write_text(content, encoding="utf-8")
    ctx, doc = show({"Tern Desk": {"file": "bare.png"}})
    assert doc["logos"]["shown"] == [] and why in doc["logos"]["skipped"][0]["reason"] and not overlays.load(ctx)


@pytest.mark.parametrize("file", ["none.png", "mark.svg", "broken.png"])
def test_a_file_that_cannot_be_shown_is_named(show, file):
    (show.folder / "broken.png").write_bytes(b"no picture")
    (show.folder / "broken.licence.txt").write_text("ours")
    _, doc = show({"Tern Desk": {"file": file}})
    assert doc["logos"]["shown"] == [] and file in doc["logos"]["skipped"][0]["reason"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_mention_without_room_waits_for_the_next(show, monkeypatch):
    from rushes.stages import graphics as G

    names = {"Tern Desk": NAMES["Tern Desk"]}
    wall = (0.0, 0.0, 1.0, 0.99)
    monkeypatch.setattr(G, "_faces", lambda ctx, pieces, a, b, segs=None, **k: [wall] if a < 5 else [tuple(FACE)])
    _, doc = show(names)
    assert [r["out0"] for r in doc["logos"]["shown"]] == [10.0]  # not at 3 s, where somebody fills the frame
    monkeypatch.setattr(G, "_faces", lambda *a, **k: [wall])
    _, doc = show(names)
    assert doc["logos"]["shown"] == [] and "no place clear" in doc["logos"]["skipped"][0]["reason"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_logo_keeps_off_the_marked_line_and_the_text_of_a_clip(show, monkeypatch):
    from rushes.stages import graphics as G

    names = {"Tern Desk": NAMES["Tern Desk"]}
    free = show(names)[1]["logos"]["shown"][0]["box"]
    line = (free["x"], free["y"], free["w"], free["h"])
    for patch in ("_page_lines", "blocks"):
        with monkeypatch.context() as m:
            if patch == "blocks":
                m.setattr(G._BrollText, "blocks", lambda self, a, b, line=line: [(a, b, line)])
            else:
                real = G._read
                spans = {"spans": [{"out0": 2.0, "out1": 7.0, "picture": {"page": {"line": list(line)}}}]}
                m.setattr(G, "_read", lambda c, n, d, real=real, spans=spans: spans if n == "broll" else real(c, n, d))
            box = show(names)[1]["logos"]["shown"][0]["box"]
        assert apart(corners(box), corners(free)), patch


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_one_can_be_taken_out_in_review(show):
    ctx, doc = show(NAMES)
    src = doc["logos"]["shown"][0]["src"]
    (ctx.take / "edits.json").write_text(json.dumps({"graphics": [{"kind": LG.KIND, "t": src, "hide": True}]}))
    ctx.stage = "graphics"
    load_stages()["graphics"].fn(ctx)
    got = read_artifact(ctx.w("graphics.json"), "graphics")["logos"]
    assert [r["name"] for r in got["shown"]] == ["Harbour Paint"] and "Review" in got["skipped"][0]["reason"]


def test_the_longer_name_is_meant():
    logos = [
        {"name": n, "phrases": p}
        for n, p in (("Tern", ["Tern"]), ("Tern Desk", ["Tern Desk"]), ("Paint", ["paint", "the brush"]))
    ]
    words = [[k, k + 0.5, w] for k, w in enumerate("The Tern Desk, and Tern's brush. The brush!".split())]
    got = LG.mentions(words, logos)
    assert got == {"Tern Desk": [(1.0, "Tern Desk")], "Tern": [(4.0, "Tern")], "Paint": [(6.0, "the brush")]}


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_name_inside_another_is_not_reported_as_an_ordinary_word(show):
    _, doc = show({"Tern": {"file": "paint.png"}, "Tern Desk": NAMES["Tern Desk"]}, said="I use Tern Desk daily".split())
    assert [r["name"] for r in doc["logos"]["shown"]] == ["Tern Desk"]
    (skipped,) = doc["logos"]["skipped"]
    assert skipped["name"] == "Tern" and "Tern Desk" in skipped["reason"] and "small letters" not in skipped["reason"]


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (3840, 2160)])
@pytest.mark.parametrize("shape", [(400, 400), (1200, 150), (150, 1200)])
def test_the_logo_is_shown_whole_and_stands_out(tmp_path, size, shape):
    W, H = size
    for colour, ground in (((10, 20, 30, 255), LG.LIGHT), ((255, 250, 240, 255), LG.DARK)):
        im = LG.card(draw(tmp_path / "x.png", colour, shape), W, H)
        assert im.getpixel((im.width // 2, 2))[:3] == ground and im.getpixel((im.width // 2, im.height // 2))[:3] == colour[:3]
        assert im.width <= 0.42 * W + 2 and im.height <= 0.3 * min(W, H) and im.getpixel((0, 0))[3] < 20
        rgb = np.asarray(im.convert("RGB")).astype(int)
        ink = np.argwhere(np.abs(rgb - np.array(colour[:3])).sum(-1) < 30)
        (y0, x0), (y1, x1) = ink.min(0), ink.max(0) + 1
        want = (shape[0] - 40) / (shape[1] - 40)
        assert (x1 - x0) / (y1 - y0) == pytest.approx(want, rel=0.12)  # never stretched or cut
        assert x0 > 0 and y0 > 0 and x1 < im.width and y1 < im.height


@pytest.mark.parametrize(
    ("name", "said", "count"),
    [
        ("C++", "the plan c works", 0),
        ("C++", "we wrote it in C++, then", 1),
        ("C#", "vitamin c", 0),
        (".NET", "the net is torn", 0),
        (".NET", "it runs on .NET now", 1),
        ("Tern Desk", "we saw a tern. Desk work is dull", 0),
        ("Ahoy! Mail", "we use Ahoy! Mail daily", 1),
        ("Dr Harbour", "a cake by Dr. Harbour", 1),
        ("Dr. Paint", "ask Dr. Paint about it", 1),
        ("Cafe\u0301 Nine", "at Café Nine", 1),
    ],
)
def test_ordinary_words_are_no_name(name, said, count):
    words = [[k, k + 0.5, w] for k, w in enumerate(said.split())]
    assert len(LG.mentions(words, [{"name": name, "phrases": [name]}])[name]) == count


def test_a_black_and_white_logo_shows_both(tmp_path):
    im = Image.new("RGBA", (400, 200))
    ImageDraw.Draw(im).ellipse((0, 0, 190, 199), fill="black")
    ImageDraw.Draw(im).ellipse((210, 0, 399, 199), fill="white")
    im.save(tmp_path / "bw.png")
    card = LG.card(tmp_path / "bw.png", 1920, 1080).convert("L")
    ground = card.getpixel((card.width // 2, 3))
    assert 60 < ground < 195


def test_a_sideways_photo_of_a_logo_stands_upright(tmp_path):
    im = Image.new("RGB", (400, 100), "white")
    exif = im.getexif()
    exif[0x0112] = 6
    im.save(tmp_path / "x.jpg", exif=exif)
    assert LG._open(tmp_path / "x.jpg").size == (100, 400)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_two_names_at_once_and_an_earlier_card_stand_apart(show, monkeypatch):
    from rushes.stages import graphics as G

    said = "the tern desk and harbour paint".split()
    first, second = show(NAMES, said=said, step=0.4)[1]["logos"]["shown"]
    assert second["out0"] < first["out1"] and apart(corners(first["box"]), corners(second["box"]))
    there = tuple(first["box"][k] for k in "xywh")
    monkeypatch.setattr(G, "_overlay_boxes", lambda ctx, a, b: [there])
    for r in show(NAMES, said=said, step=0.4)[1]["logos"]["shown"]:
        assert apart(corners(r["box"]), corners(first["box"]))


@pytest.mark.parametrize(
    ("said", "at"),
    [
        ("we hang up a lantern", []),
        ("we hang the lantern up and we plan it in Lantern", [10.0]),
        ("we plan it in Lantern.", [4.0]),
        ("we plan it in LANTERN's app", [4.0]),
        ("Lantern is where we plan", [0.0]),  # it may begin a sentence
        ("Lantern light is dim. Bring me another lantern.", []),  # here it is an ordinary word: said small as well
        ("Lantern light needs a lantern. We like Lantern", [7.0]),
    ],
)
def test_a_name_of_one_word_needs_its_capital_letter(said, at):
    words = [[float(k), k + 0.5, w] for k, w in enumerate(said.split())]
    got = LG.mentions(words, [{"name": "Lantern", "phrases": ["Lantern"]}])["Lantern"]
    assert [t for t, _ in got] == at


@pytest.mark.parametrize(
    ("phrase", "said", "count"),
    [
        ("iPaint", "we use iPaint", 1),
        ("iPaint", "we use Ipaint", 1),
        ("iPaint", "we use ipaint", 0),
        ("C++", "written in c++ here", 1),  # its signs already say that it is no ordinary word
        ("Paint3", "made in paint3 today", 1),
        ("ternctl", "we type ternctl here", 1),  # its owner writes it small
        ("潮", "これは 潮 です", 1),  # no capital letters in this script
        ("Paint", "we use PAINTED walls", 0),
    ],
)
def test_what_stands_for_the_capital_letter(phrase, said, count):
    words = [[k, k + 0.5, w] for k, w in enumerate(said.split())]
    assert len(LG.mentions(words, [{"name": "x", "phrases": [phrase]}])["x"]) == count


def test_an_ordinary_word_shows_no_logo_and_the_run_says_why(show):
    _, doc = show({"Lantern": {"file": "tern.png"}}, said="we hang up a lantern".split())
    assert doc["logos"]["shown"] == [] and "ordinary word" in doc["logos"]["skipped"][0]["reason"]


def test_a_logo_with_damaged_camera_data_is_skipped_and_named(show):
    im = Image.new("RGB", (300, 200), "navy")
    im.save(show.folder / "hurt.webp", exif=b"Exif\x00\x00broken data that is no TIFF header")
    (show.folder / "hurt.licence.txt").write_text("ours")
    _, doc = show({"Tern Desk": {"file": "hurt.webp"}})
    assert doc["logos"]["shown"] == [] and "hurt.webp does not open" in doc["logos"]["skipped"][0]["reason"]
