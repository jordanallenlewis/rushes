"""The promise of `rushes.look`: a value that is said to be sure is right, also on clips the reader was not made with (#1049).

A few clips of every kind run with the unit tests. The judging sets run with the end-to-end tests, and as a table
with ``python -m tests.look_set``.
"""

from __future__ import annotations

import shutil
from dataclasses import replace

import pytest

from . import look_scenes, look_set, look_sounds

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture(autouse=True, scope="module")
def _folder(tmp_path_factory):
    patch = pytest.MonkeyPatch()
    if not look_set.folder().is_dir():  # a set that was made before is used again
        patch.setenv("RUSHES_LOOK_SET", str(tmp_path_factory.mktemp("look-set")))
    yield
    patch.undo()


def _wrong(got) -> tuple[list[str], int]:
    """(what was said to be sure and is wrong, how many sure values there were)."""
    sure = [(c, k, x) for c, r in got for k, x in r.items() if x[1] >= look_set.SURE]
    return [f"{c.name}: {k} = {x[2]!r}, not {x[3]!r}, {round(100 * x[1])} % sure" for c, k, x in sure if not x[0]], len(sure)


def _named(clips: list, *names: str) -> list:
    return [next(c for c in clips if c.name == n) for n in names]


def test_words_with_an_edge_on_any_ground_are_right_or_asked():
    """#1049, MUST 1: white words with a yellow highlight and a dark edge on grey were "grey", 82 % sure."""
    base = look_set.TUNE[1]
    clips = [
        look_set.Clip(f"edge-{m}-{g[1:]}", m, base.font, accent="#ffd400", outline=0.1, ground=g, seconds=7.5)
        for m, g in (("pillow", "#606060"), ("libass", "#808080"), ("pillow", "#a0a0a0"), ("libass", "#c8c8c8"))
    ]
    got = [look_set._one(c) for c in clips]
    wrong, _ = _wrong(got)
    assert not wrong
    assert all(r["colour.ink"][0] and r["colour.accent"][0] and r["colour.job"][0] for _, r in got)


def test_a_few_unseen_clips_are_right_where_they_are_sure():
    """With the faces that come with Rushes, so that every computer judges the same clips."""
    sans, serif, poster = (
        next(f for f in look_set.FONTS_TUNE if f.file.stem == n)
        for n in ("Inter-700", "InstrumentSerif-Regular", "Anton-Regular")
    )
    clips = _named(look_set.FRESH, "fresh-pillow-06", "fresh-libass-08", "fresh-large-libass-1")
    some = [replace(c, name=f"{c.name}-ours", font=f, large=c.large and poster) for c, f in zip(clips, (poster, serif, sans))]
    wrong, n = _wrong([look_set._one(c) for c in some])
    assert not wrong and n >= 25


def test_a_blurred_copy_is_asked_about():
    """#1049, MUST 3: "No words are on screen, 100 % sure", and the profile switched the captions off."""
    from rushes.look import propose, read

    clip = look_set.Clip(
        "blurred", "pillow", look_set.TUNE[1].font, cap=0.036, ground="rocket-frost.webm", outline=0.1, soft=0.13, seconds=9.6
    )
    doc = read.read(look_set.make(clip, look_set.folder()))
    kind = doc["values"]["text.kind"]
    assert kind["value"] != "none" or kind["sure"] < read.SURE
    if kind["value"] == "none":
        keys, _, left = propose.chosen(propose.propose(doc))
        assert "words" in left and "captions.burn" not in keys


def test_thin_letters_of_a_small_copy_are_asked_about():
    """What a stroke of two pixels cannot tell is not said to be sure: colours, weight, serifs."""
    serif = next(f for f in look_set.FONTS_TUNE if f.file.stem == "InstrumentSerif-Regular")
    clip = look_set.Clip("thin", "libass", serif, cap=0.04, ink="#ffe14a", ground="#3c4650", outline=0.08, soft=0.4)
    _, got = look_set._one(clip)
    assert got["text.kind"][0]
    assert not [
        k for k in ("text.serif", "text.outline", "colour.ink", "colour.accent") if k in got and got[k][1] >= look_set.SURE
    ]


def test_a_yellow_box_and_a_white_one_are_not_one_look():
    """On clips, not on numbers written by hand: under a box nobody can tell an outline, and the box was then not compared."""
    from rushes.look import match

    sans = next(f for f in look_set.FONTS_TUNE if f.file.stem == "Inter-700")
    yellow, white = (
        look_set._reading(
            look_set.Clip(
                f"box-{h[1:]}", "libass", sans, ink="#101010", box=1.0, plate=h, style="plate", ground="#506070", seconds=7.5
            )
        )[1]
        for h in ("#ffe14a", "#ffffff")
    )
    parts = {p["part"]: p["score"] for p in match.compare(yellow, white)["parts"]}
    assert parts["edge"] is not None and parts["edge"] <= 30
    assert match.compare(yellow, white)["score"] < 90 and match.compare(yellow, yellow)["score"] == 100


def test_boxes_in_colour_and_shadows():
    sans = next(f for f in look_set.FONTS_TUNE if f.file.stem == "Inter-700")
    plate = look_set.Clip(
        "plate", "libass", sans, ink="#101010", box=1.0, plate="#ffe14a", style="plate", ground="#506070", seconds=7.5
    )
    shadow = look_set.Clip("shadow", "pillow", sans, style="shadow", ground="#8a8f94", seconds=7.5)
    (_, a), (_, b) = look_set._one(plate), look_set._one(shadow)
    assert a["text.plate"][0] and a["text.plate"][1] >= look_set.SURE and a["text.box"][0]
    assert b["text.outline"][1] < look_set.SURE  # neither an outline nor nothing: a question


def test_music_rooms_and_hits():
    wrong, n = _wrong([look_set._one(s) for s in look_sounds.FRESH])
    assert not wrong and n >= 60


def _under_forty(clips: list) -> float:
    """The share of pairs of clips that have nothing to do with each other and score under 40."""
    from rushes.look import match

    got = [look_set._reading(c)[1] for c in clips]
    all_ = [match.compare(a, b)["score"] for a in got for b in got if a is not b]
    told = [x for x in all_ if x is not None]
    return sum(x < 40 for x in told) / len(told)


@pytest.mark.e2e
@pytest.mark.parametrize("clips", [look_set.FRESH[::3], look_scenes.JUDGE[::3]], ids=["words", "scenes"])
def test_what_is_sure_is_right_on_clips_the_reader_was_not_made_with(clips):
    """One in twenty may be wrong. A third of the judging sets; ``python -m tests.look_set`` reads all of them."""
    got = look_set.measure(clips)
    # with the few fonts Rushes brings along (Windows) the clips are more alike, rightly
    if clips[0] in look_set.FRESH and sum(f.file.is_file() for f in look_set.FONTS_FRESH) >= 4:
        assert _under_forty([c for c in clips if not c.large and c.soft == 1]) >= 0.7
    wrong, n = _wrong(got)
    assert len(wrong) <= 0.02 * n, wrong
    for name, (_, _right, sure, both) in look_set.table(got).items():
        assert sure - both <= max(1, 0.05 * sure), (name, wrong)
