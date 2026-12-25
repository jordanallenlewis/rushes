"""The starter styles (`examples/styles`): they load, are safe to share, survive the trip, keep the house rules for
captions, zooms and cuts, use only settings that act, and no two of them look alike."""

from __future__ import annotations

import copy
import itertools
import json
import math
import re
from pathlib import Path

import pytest

import rushes.stages  # noqa: F401  (registers every stage, with the settings it reads)
from rushes import profiles as P
from rushes import share
from rushes.audio.soundscape import Asset, choose
from rushes.captions_place import text_measurer
from rushes.cli import main
from rushes.pipeline import REGISTRY
from rushes.stages.captions import _oklab, active_colour, relative_luminance
from rushes.stages.cut import build_edl

from .conftest import has_ffmpeg
from .test_highlights import _ride_ctx

ROOT = Path(__file__).parents[1]
STYLES = ROOT / "examples" / "styles"
PAGES = ROOT / "docs" / "styles"
SUFFIX = ".rushes-profile.toml"  # style_word: the old name, which these files keep so that links to them do
NAMES = [
    "action-and-sport",
    "calm-and-slow",
    "fast-upright-short",
    "made-by-hand",
    "product-demo",
    "screen-lesson",
    "talk-to-camera",
    "travel-day",
    "two-person-interview",
    "voice-over-pictures",
]
# no speech carries these: their shots are chosen by picture and sound
WITHOUT_SPEECH = {"action-and-sport"}
PAIRS = list(itertools.combinations(NAMES, 2))
SECTIONS = [
    "## What it is for",
    "## What it is not for",
    "## What you need",
    "## When something is missing",
    "## Why it looks and sounds like this",
    "## What it cannot do yet",
    "## Best clip for a preview",
]


def file_of(name: str) -> Path:
    return STYLES / f"{name}{SUFFIX}"


@pytest.fixture(scope="module")
def styles() -> dict[str, P.Profile]:
    return {n: P.load(str(file_of(n))) for n in NAMES}


def own(name: str) -> dict:
    """The settings the style's own file names, as flat keys."""
    return share.read(file_of(name).read_bytes()).values


# ------------------------------------------------------------------------------------------------ the files
def test_there_are_exactly_these_styles():
    assert sorted(p.name.removesuffix(SUFFIX) for p in STYLES.glob("*.toml")) == NAMES


@pytest.mark.parametrize("name", NAMES)
def test_a_style_loads_without_an_unknown_key_or_a_warning(styles, name):
    assert P.validate(styles[name]) == []
    assert P.warnings(styles[name]) == []


@pytest.mark.parametrize("name", NAMES)
def test_a_style_passes_the_checks_of_a_shared_file_and_is_written_as_rushes_writes_it(name):
    raw = file_of(name).read_bytes().replace(b"\r\n", b"\n")
    shared = share.read(raw)
    assert shared.text().encode() == raw, "write the file with `rushes style export`, not by hand"
    assert share.name_problem(name) is None
    assert shared.values["description"]


@pytest.mark.parametrize("name", NAMES)
def test_a_style_survives_import_export_and_import_again(tmp_path, capsys, name):
    first, second = tmp_path / "first", tmp_path / "second"
    want = share.effective(P.load(str(file_of(name))))
    assert main(["profile", "import", str(file_of(name)), "--dir", str(first), "--json"]) == 0
    sent = tmp_path / f"{name}{SUFFIX}"
    assert main(["profile", "export", name, "--profile-path", str(first), "-o", str(sent), "--json"]) == 0
    assert main(["profile", "import", str(sent), "--dir", str(second), "--json"]) == 0
    capsys.readouterr()
    for folder in (first, second):
        got = P.load(name, [str(folder)])
        assert share.effective(got) == want
        assert P.validate(got) == []
    assert {k: v for k, v in share.read(sent.read_bytes()).values.items()} == own(name)


# ------------------------------------------------------------------------------------------------ settings that act
def _declared(key: str) -> bool:
    """A stage says it reads ``key``: by its name, or by a table above it."""
    parts = key.split(".")
    above = {".".join(parts[:n]) for n in range(1, len(parts) + 1)}
    return any(r in above or r.startswith(key + ".") for st in REGISTRY.values() for r in st.reads)


@pytest.mark.parametrize("name", NAMES)
def test_every_setting_is_read_by_a_stage_and_changes_the_built_in(styles, name):
    builtin = own(name)["extends"].removeprefix("builtin:")
    usual = P.load(builtin)
    for key, value in own(name).items():
        if key in ("description", "extends"):
            continue
        if key != "platforms":
            assert _declared(key), f"no stage reads {key}"
        assert usual.get(key) != value, f"{key} says what {builtin} already says"


# a setting -> what has to be on for it to act (docs/stages)
NEEDS = {
    "sound.beat_align": lambda p: False,  # moves only the start of a second track at a crossfade: never a cut
    "sound.music_mood": lambda p: p.get("sound.music") == "auto",
    "sound.music_under_db": lambda p: p.get("sound.music") != "none",
    "sound.music_gap_db": lambda p: p.get("sound.music") != "none",
    "sound.peak_dip_db": lambda p: p.get("sound.music") != "none",
    "sound.bookend_max_s": lambda p: p.get("sound.music_where") == "bookends",
    "sound.ambience_db": lambda p: p.get("sound.ambience") != "none",
    "sound.sfx_on": lambda p: p.get("sound.sfx") != "off",
    "sound.sfx_density": lambda p: p.get("sound.sfx") != "off",
    "audio.duck_": lambda p: p.get("sound.music") != "none",
    "audio.music_duck_db": lambda p: False,  # only for a music file named in audio.music, which a style cannot carry
    "audio.deess": lambda p: p.get("audio.chain") == "simple",
    **{
        f"audio.{k}": lambda p: p.get("audio.chain") == "voice"
        for k in ("breaths_db", "expander", "level_lra", "warmth", "deplosive", "deesser", "tone_match", "air_db")
    },
    "captions.style": lambda p: p.get("captions.highlight") == "auto",
    "captions.candidates": lambda p: p.get("captions.place") == "auto",
    "captions.emphasis_": lambda p: p.get("captions.mode") == "emphasis",
    "captions.keyword_colour": lambda p: p.get("captions.highlight") == "both",
    "camoverlay.": lambda p: p.get("camoverlay.enabled"),
    "layout.": lambda p: p.get("layout.enabled"),
    "graphics.": lambda p: p.get("graphics.enabled"),
    "chapters.": lambda p: p.get("chapters.strip"),
    "skin.": lambda p: p.get("skin.enabled"),
    "broll.": lambda p: p.get("broll.enabled"),
    "cut.silence_db": lambda p: p.get("cut.engine") in ("silence", "auto-editor"),
    "cut.min_piece": lambda p: p.get("cut.engine") != "highlights",
    "cut.pre_roll": lambda p: p.get("cut.engine") == "words",
    "moves.": lambda p: p.get("moves.style") != "off",
    "shorts.": lambda p: p.get("shorts.enabled"),
    "thumbnails.poster.": lambda p: p.get("thumbnails.style") == "poster",
    "thumbnails.band.": lambda p: p.get("thumbnails.style") == "band",
}
SWITCHES = {"camoverlay.enabled", "layout.enabled", "graphics.enabled", "chapters.strip", "skin.enabled", "broll.enabled"}
SWITCHES |= {"moves.style", "shorts.enabled"}


@pytest.mark.parametrize("name", NAMES)
def test_no_setting_waits_for_another_one_that_is_off(styles, name):
    for key in own(name).keys() - SWITCHES:
        for start, acts in NEEDS.items():
            if key == start or (start[-1] in "._" and key.startswith(start)):
                assert acts(styles[name]), f"{key} does nothing in {name}"


PLAYS = {
    "action-and-sport": "upbeat-pulse",
    "calm-and-slow": "calm-pad",
    "fast-upright-short": "upbeat-pulse",
    "made-by-hand": None,
    "product-demo": "upbeat-pulse",
    "screen-lesson": "focus-drone",
    "talk-to-camera": "warm-keys",
    "travel-day": "warm-keys",
    "two-person-interview": None,
    "voice-over-pictures": "calm-pad",
}


def test_the_mood_of_a_style_plays_the_track_its_page_names(styles):
    """In every section, not only in the one whose usual tempo suits the mood."""
    pack = [("calm-pad", 72, "calm"), ("warm-keys", 84, "warm"), ("upbeat-pulse", 112, "upbeat"), ("focus-drone", 60, "focus")]
    tracks = [Asset(i, Path(i), "music", "pack", {"bpm": b, "mood": m, "licence": "CC0-1.0"}) for i, b, m in pack]
    secs = [{"name": n, "t0": i * 40.0, "t1": i * 40.0 + 40} for i, n in enumerate(("intro", "body", "outro"))]
    for name, prof in styles.items():
        music, mood = prof.get("sound.music"), prof.get("sound.music_mood")
        assert music == ("none" if PLAYS[name] is None else "auto"), name
        if music != "none":
            assert mood != "auto", name
            for plan in (secs, secs[1:2]):
                assert {c["chosen"] for c in choose(tracks, plan, mood)} == {PLAYS[name]}, name
        if "sound.music_mood" in own(name):
            assert f"`{PLAYS[name]}`" in (PAGES / f"{name}.md").read_text(encoding="utf-8"), name


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_action_cuts_short_shots_on_the_beat(tmp_path, styles):
    """On made-up signals of a ride: every shot is one to two and a half seconds and ends on a beat of the track."""
    settings = {k: v for k, v in own("action-and-sport").items() if k.split(".")[0] in ("cut", "sound", "audio")}
    ctx = _ride_ctx(tmp_path, **{"sound.music": styles["action-and-sport"].get("sound.music")}, **settings)
    ctx.profile.values["render.fps"] = 30.0
    edl = build_edl(ctx)
    music = json.loads(ctx.w("music.json").read_text(encoding="utf-8"))
    assert music["on_beat"] and music["asset"]["id"] == "upbeat-pulse"
    lengths = [p["out1"] - p["out0"] for p in edl["pieces"]]
    assert len(lengths) >= 12 and min(lengths) >= 1.0 and max(lengths) <= 2.5 + 1 / 30
    ends = [round(p["out1"], 3) for p in edl["pieces"]]
    assert all(min(abs(e - b) for b in music["beats"]) <= 0.5 / 30 + 0.002 for e in ends)


# ------------------------------------------------------------------------------------------------ the house rules
@pytest.mark.parametrize("name", NAMES)
def test_the_house_rules(styles, name):
    p = styles[name]
    # captions: one line, no dark glow, box or shade behind it, the spoken word in colour
    assert p.get("captions.mode") == "running"
    assert p.get("captions.show") == "cue"
    assert p.get("captions.lines") == 1
    assert p.get("captions.highlight") in ("spoken", "both")
    assert (p.get("captions.box"), p.get("captions.shadow"), p.get("captions.scrim")) == (0, 0, "off")
    assert p.get("captions.halo_above") == 255
    # no start or end cards, no big cards that pop up
    assert not p.get("graphics.enabled")
    assert not p.get("cards.enabled")
    # no zoom that hides part of a screen recording
    assert p.get("screen.reframe") == "off"
    if name == "screen-lesson":
        assert p.get("screen.crop_chrome") is False
    # no cut under one second, whether somebody speaks or not
    if p.get("cut.engine") == "highlights":
        assert float(p.get("cut.shot_min_s")) >= 1.0
    else:
        assert p.get("cut.min_piece") >= 1.0
        if p.get("cut.engine") == "words":  # the pause limit is applied after min_piece: a 0.6 s line needs this much air
            air = min(p.get("cut.max_pause"), p.get("cut.pre_roll") + p.get("cut.post_roll"))
            assert 0.6 + air >= 1.0
    # the simple sound chain leaves out everything in [sound]
    if p.get("audio.chain") == "simple":
        assert [p.get(f"sound.{k}") for k in ("music", "ambience", "sfx")] == ["none", "none", "off"]
    # action: a driving track or none, and never a bed of room noise
    if name in WITHOUT_SPEECH:
        assert p.get("sound.music") == "none" or p.get("sound.music_mood") == "upbeat"
        assert p.get("cut.on_beat") == "always" and float(p.get("cut.shot_max_s")) <= 3.0
        assert p.get("sound.ambience") == "none"


@pytest.mark.parametrize("name", NAMES)
def test_the_accent_is_shown_as_written_and_reads(styles, name):
    """``active_colour`` moves an accent that is hard to read or too close to the text: these need no help."""
    brand = {"text_color": "#FFFFFF", "outline_color": "#101010"} | styles[name].section("brand_values")
    assert active_colour(brand) == brand["accent_color"]
    light, dark = relative_luminance(brand["text_color"]), relative_luminance(brand["outline_color"])
    assert (light + 0.05) / (dark + 0.05) >= 7


LINE = "and this is the part that nobody ever tells you about before you start on it"


def _squeeze(p: P.Profile, chars: int, size: float, w: int, h: int) -> float:
    """How far the widest caption line is narrowed to fit (1 = not at all), as ``captions.build_subs`` does it."""
    words = (LINE.upper() if p.get("captions.case") == "upper" else LINE).split()
    lines = [" ".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, len(words) + 1)]
    measure = text_measurer("Inter", bool(p.get("captions.bold")))
    if measure is None:
        pytest.skip("no caption font measurer here")
    fs = round(h * size)
    return min(
        1.0,
        (w * (0.8 if h > w else 0.68) - 2 * fs * p.get("captions.outline"))
        / max(measure(x, fs) for x in lines if len(x) <= chars),
    )


@pytest.mark.parametrize("name", NAMES)
def test_captions_read_on_a_phone_and_are_not_squeezed(styles, name):
    """On a phone 390 px wide the letters are at least 12 px high in the style's own frame. The Shorts of a wide style
    take ``captions.size`` and ``captions.max_chars`` from the style's own file, so those have to fit them too."""
    p, mine = styles[name], own(name)
    w, h = p.get("render.width"), p.get("render.height")
    size, chars = p.get("captions.size"), p.get("captions.max_chars")
    assert 390 / w * h * size >= 12
    assert _squeeze(p, chars, size, w, h) >= 0.8
    if p.get("shorts.enabled") and p.get("shorts.count"):
        upright = _squeeze(p, mine.get("captions.max_chars", 18), mine.get("captions.size", 0.056), 1080, 1920)
        assert upright >= 0.9


# ------------------------------------------------------------------------------------------------ no two alike
def _grade(p: P.Profile) -> dict[str, float]:
    pairs = dict(x.split("=") for x in str(p.get("picture.eq") or "").split(":") if x)
    g = {k: float(v) for k, v in pairs.items()}
    return {
        "contrast": g.get("contrast", 1.0),
        "saturation": g.get("saturation", 1.0),
        "light": g.get("gamma", 1.0) + g.get("brightness", 0.0),
        "warmth": g.get("gamma_r", 1.0) - g.get("gamma_b", 1.0),
    }


def differences(a: P.Profile, b: P.Profile) -> set[str]:
    """The parts of the picture in which a viewer sees that these are two styles. Colours of the text alone never
    count: ten copies in other colours are one style."""
    out = set()
    far = lambda k, d: abs(float(a.get(k)) - float(b.get(k))) >= d  # noqa: E731
    other = lambda *keys: sum(a.get(k) != b.get(k) for k in keys)  # noqa: E731
    size = max(a.get("captions.size"), b.get("captions.size")) / min(a.get("captions.size"), b.get("captions.size"))
    shape = [size >= 1.12, far("captions.position", 0.04), far("captions.max_chars", 6)]
    if sum(shape) + other("captions.case", "captions.bold", "captions.animate") >= 2:
        out.add("captions")
    ga, gb = _grade(a), _grade(b)
    if any(abs(ga[k] - gb[k]) >= d for k, d in {"contrast": 0.05, "saturation": 0.1, "light": 0.04, "warmth": 0.05}.items()):
        out.add("colour")
    pause = lambda p: float(p.get("cut.max_pause"))  # noqa: E731
    if other("cut.engine") or max(pause(a), pause(b)) / min(pause(a), pause(b)) >= 1.3:
        out.add("rhythm")
    keys = ("render.height", "picture.fit", "camoverlay.enabled", "layout.enabled", "moves.style", "moves.flow")
    if other(*keys, "chapters.strip", "transitions.broll_in"):
        out.add("framing")
    look = lambda p: {  # noqa: E731
        "face": ("face",),
        "band": ("band", p.get("thumbnails.band.position")),
        "poster": ("poster", *(p.get(f"thumbnails.poster.{k}") for k in ("look", "position", "crop"))),
    }[p.get("thumbnails.style")]
    if look(a) != look(b):
        out.add("thumbnail")
    return out


@pytest.mark.parametrize(("a", "b"), PAIRS, ids=[f"{a}/{b}" for a, b in PAIRS])
def test_no_two_styles_look_alike(styles, a, b):
    seen = differences(styles[a], styles[b])
    assert len(seen) >= 4, f"{a} and {b} differ only in: {', '.join(sorted(seen)) or 'nothing a viewer sees'}"


def test_the_captions_of_every_pair_can_be_told_apart(styles):
    """In shape, or plainly in the colour of the spoken word."""
    for a, b in PAIRS:
        gap = math.dist(*(_oklab(styles[n].get("brand_values.accent_color")) for n in (a, b)))
        assert "captions" in differences(styles[a], styles[b]) or gap >= 0.1, (a, b)


def test_a_copy_in_other_colours_counts_as_the_same_style(styles):
    first = styles["talk-to-camera"]
    twin = copy.deepcopy(first)
    twin.values["brand_values.accent_color"] = "#40E0FF"
    twin.values["brand_values.text_color"] = "#FFFFE0"
    assert differences(first, twin) == set()


def test_the_styles_do_not_all_sound_alike(styles):
    keys = (
        "sound.music",
        "sound.music_mood",
        "sound.music_where",
        "sound.music_under_db",
        "sound.ambience",
        "sound.sfx",
        "audio.denoise",
    )
    heard = {n: tuple(str(p.get(k)) for k in keys) for n, p in styles.items()}
    assert len(set(heard.values())) == len(NAMES), json.dumps(heard, indent=1)


# ------------------------------------------------------------------------------------------------ the pages
@pytest.mark.parametrize("name", NAMES)
def test_every_style_has_an_honest_page(name):
    text = (PAGES / f"{name}.md").read_text(encoding="utf-8")
    at = [text.find(s) for s in SECTIONS]
    assert -1 not in at and at == sorted(at)
    assert f"{name}{SUFFIX}" in text
    named = set(re.findall(r"`([a-z_]+(?:\.[a-z_]+)+)(?: = [^`]*)?`", text))
    missing = own(name).keys() - named - {"description", "extends", "platforms"}
    assert not missing, f"the page gives no reason for {sorted(missing)}"
    known = {k for k, _ in share.schema_leaves()} | P.load("base").values.keys()
    unknown = {k for k in named if not any(x == k or x.startswith(k + ".") for x in known)}
    assert not unknown, f"the page names settings that do not exist: {sorted(unknown)}"


@pytest.mark.parametrize("name", NAMES)
def test_a_page_quotes_the_values_of_its_file(name):
    """A row of the reasons table is ``| `key` = value | reason |``: the value is the one in the file."""
    text = (PAGES / f"{name}.md").read_text(encoding="utf-8")
    rows = dict(re.findall(r"`([a-z_.]+) = ([^`]+)`", text))
    for key, value in own(name).items():
        if key not in ("description", "extends", "platforms"):
            assert key in rows, f"{key} has no row"
            assert json.loads(rows[key]) == value, key


def test_the_index_lists_every_style():
    text = (PAGES / "README.md").read_text(encoding="utf-8")
    assert all(f"({n}.md)" in text for n in NAMES)
