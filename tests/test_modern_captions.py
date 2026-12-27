"""Running captions and graphics policy on the shipped profiles."""

import copy
import math
import re

import pysubs2
import pytest

from rushes import profiles
from rushes.render.compose import ass_filter
from rushes.stages.captions import _oklab, active_colour, build_subs, chunk_words, cue_records, reading_rules, relative_luminance
from rushes.stages.qa import QARun, caption_alignment_errors, caption_policy_gate
from rushes.stages.shorts import vertical_captions


@pytest.mark.parametrize("name", [p.stem for p in profiles.BUILTIN.glob("*.toml")])
def test_default_edit(name):
    profile = profiles.load(name)
    c = profile.section("captions")
    assert c["subtitles"] == "auto" and c["burn"] is (name == "short-vertical")  # upright: in the picture
    assert c["mode"] == "running" and c["lines"] == 1 and c["highlight"] == "spoken"
    assert not any(c[k] for k in ("accent_numbers", "accent_words", "shadow", "box"))
    assert c["scrim"] == "off" and c["halo_above"] == 255
    assert not any(
        profile.get(k) for k in ("graphics.enabled", "cards.enabled", "chapters.strip", "render.intro", "render.outro")
    )
    g = profile.section("graphics")
    assert not any(g[k] for k in ("chapter_cards", "link_cards", "phrase_cards", "subscribe"))
    assert not any(g[k]["template"] for k in ("lower_third", "title_card", "end_card"))
    assert g["end_screen"]["layout"] == "none"


@pytest.mark.parametrize("name", ["talking-head", "short-vertical"])
def test_one_line(name):
    p = profiles.load(name)
    C = p.section("captions")
    W, H = p.get("render.width"), p.get("render.height")
    words = [
        [i * 0.24, i * 0.24 + 0.19, t]
        for i, t in enumerate("Watch the light move across the room. Now the shadows soften at the edges.".split())
    ]
    rules = reading_rules(C)
    chunks = chunk_words(words, C["max_chars"], C["lines"], rules)
    assert all(len(c) > 1 for c in chunks)
    cues = cue_records(chunks, [], C["max_chars"], 1, rules)
    assert all("\n" not in c["text"] and "fast" not in c.get("flags", []) for c in cues)
    chunks.append([[4, 5.8, "W" * 40]])
    subs = build_subs(chunks, {"captions": C, "brand": {}}, W, H)
    back = pysubs2.SSAFile.from_string(subs.to_string("ass"))
    assert all(ev.style == "Cap" and "\n" not in ev.plaintext and r"\blur" not in ev.text for ev in back)
    assert r"\fscx" in back[-1].text
    for text in {e.plaintext for e in back}:
        assert len({tuple(re.findall(r"\\fscx\d+", e.text)) for e in back if e.plaintext == text}) == 1
    expected = words + chunks[-1]
    assert not caption_alignment_errors(back, expected, active_colour({}), True)
    back[0].end += 100
    assert caption_alignment_errors(back, expected, active_colour({}), True)


def test_the_spoken_word_is_bright_and_not_the_text_colour():
    for accent in ("#FFD400", "#1484BD", "#E7C85B"):  # a usable brand colour stays as it is, a yellow never turns mustard
        assert active_colour({"accent_color": accent}) == accent
    for accent in ("#FFFFFF", "#000000", "#0B3D91", "#FFFDF0"):
        colour = active_colour({"accent_color": accent})
        assert (relative_luminance(colour) + 0.05) / (relative_luminance("#101010") + 0.05) >= 4.5
        assert math.dist(_oklab(colour), _oklab("#FFFFFF")) >= 0.14


def test_requested_cards_and_rows(ctx_factory, tmp_path):
    ctx = ctx_factory()
    ctx.profile = profiles.load("talking-head")
    ctx.w("captions.ass").parent.mkdir(parents=True, exist_ok=True)
    c = ctx.profile.section("captions")
    subs = build_subs(
        [[[0, 0.4, "hello"], [0.4, 1, "world"]]], {"captions": c | {"lines": 2, "max_chars": 6}, "brand": {}}, 1920, 1080
    )
    assert "\n" in subs[0].plaintext
    subs.save(str(ctx.w("captions.ass")))
    r = QARun(ctx, {}, tmp_path / "video", {})
    r._arts.update(
        {
            "work/graphics.json": {"cues": [{"kind": "chapter-card"}]},
            "out/master.json": {"captions_burned": True},
            "work/words_out.json": [[0, 0.4, "hello"], [0.4, 1, "world"]],
        }
    )
    caption_policy_gate(r, {"cues": [{"text": "hello world"}]})
    assert not r.gates["requested_cards"] and not r.gates["caption_alignment"]
    ctx.profile = profiles.load(
        "talking-head",
        overrides=["graphics.enabled=true", "graphics.chapter_cards=true", "captions.lines=2", "captions.size=0.06"],
    )
    assert vertical_captions(ctx)["size"] == 0.06
    caption_policy_gate(r, {"cues": [{"text": "hello\nworld"}]})
    assert r.gates["requested_cards"] and r.gates["caption_alignment"]


def test_the_light_stays_on_its_word_until_the_next_one():
    c = profiles.load("talking-head").section("captions")
    words = [[0, 0.3, "One"], [0.4, 0.7, "two"], [1.2, 1.5, "three"]]
    subs = build_subs([words], {"captions": c, "brand": {}}, 1920, 1080)
    lit = [(e.start, e.end) for e in subs if active_colour({})[1:3] and "{\\1c" in e.text and e.text.count("{\\1c") == 2]
    assert lit[0][1] == lit[1][0]  # no dark frame between two words of one breath
    assert lit[1][1] == lit[2][0] and abs(lit[2][0] - 1200) <= 40  # nor in a pause
    assert lit[2][1] == max(e.end for e in subs)  # and the last word keeps it until the caption goes
    assert not caption_alignment_errors(subs, words, active_colour({}), True)
    # a caption whose light goes out between two words is refused
    dark = copy.deepcopy(subs)
    second = next(e for e in dark if e.start == lit[1][0])
    out = second.copy()
    second.end, out.start, out.text = 700, 700, re.sub(r"\{\\1c[^}]*\}", "", out.text)
    dark.insert(list(dark).index(second) + 1, out)
    assert any("goes out" in e for e in caption_alignment_errors(dark, words, active_colour({}), True))


@pytest.mark.parametrize(("start", "good"), [(1.0, True), (0.8, False), (1.3, False)])
def test_the_light_may_come_with_the_sound_in_the_pause_before_its_word(start, good):
    c = profiles.load("talking-head").section("captions")
    words = [[0, 0.3, "One"], [0.4, 0.7, "two"], [1.2, 1.5, "three"]]
    subs = build_subs([[*words[:2], [start, 1.5, "three"]]], {"captions": c, "brand": {}}, 1920, 1080)
    assert (not caption_alignment_errors(subs, words, active_colour({}), True)) == good
    # speech without a pause gives no room: the word before is still being said
    joined = [words[0], [0.4, 1.15, "two"], words[2]]
    assert start == 1.3 or caption_alignment_errors(subs, joined, active_colour({}), True)


def test_tied_words_do_not_delay_the_next_highlight():
    c = profiles.load("talking-head").section("captions")
    words = [[0, 0, "Here"], [0, 0, "are"], [0, 0, "the"], [0, 0.1, "new"], [0.1, 0.5, "words."]]
    subs = build_subs([words], {"captions": c, "brand": {}}, 1920, 1080)
    assert not caption_alignment_errors(subs, words, active_colour({}), True)
    assert subs[0].end < 40


def test_master_overlay_ids_catch_unrequested_cards(ctx_factory, tmp_path):
    ctx = ctx_factory()
    ctx.profile = profiles.load("talking-head")
    r = QARun(ctx, {}, tmp_path / "movie", {})
    r._arts["out/master.json"] = {"overlay_ids": ["chapter-strip-0001", "source-card-0001", "gfx-001-end-card"]}
    caption_policy_gate(r, {})
    assert not r.gates["requested_cards"]
    assert len(r.info["unrequested_cards"]) == 3
    r.master_json["overlay_ids"] = []
    caption_policy_gate(r, {})
    assert r.gates["requested_cards"]


def test_scaled_phrase_has_identical_alpha_at_every_highlight(tmp_path):
    """With fractional horizontal scaling, libass can round a word differently as the colour moves."""
    import subprocess

    import numpy as np

    from rushes.fonts import BOLD
    from tests.conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    c = profiles.load("short-vertical").section("captions")
    words = [[i * 0.5, i * 0.5 + 0.3, t] for i, t in enumerate("soften at the edges.".split())]
    subs = build_subs([words], {"captions": c, "brand": {}}, 1080, 1920, runtime=2)
    path = tmp_path / "scaled.ass"
    subs.save(str(path))
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-filter_threads",
            "1",
            "-f",
            "lavfi",
            "-i",
            "color=black@0:s=1080x1920:r=10:d=2,format=yuva420p",
            "-vf",
            f"{ass_filter(path, str(BOLD.parent))}:alpha=1,alphaextract,crop=1080:180:0:1210",
            "-threads",
            "1",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 180, 1080)
    assert frames[0].any() and np.all(frames == frames[0])
