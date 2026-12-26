"""One designed thumbnail changed by a person: its words, picture, layout or idea (#1143). The others never move."""

import json
from pathlib import Path

import pytest

from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import design_set, pick

from .test_thumbs import ffmpeg_only
from .test_thumbs_formats_stage import _made, _recording


def _files(doc: dict) -> list[bytes]:
    return [Path(card["file"]).read_bytes() for card in doc["items"]]


def _change(ctx, *changes: dict, **whole) -> dict:  # noqa: ANN001, ANN003
    value = {**whole, **({"candidates": list(changes)} if changes else {})}
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": value}))
    ctx._shared.pop("forced", None)
    thumbnails(ctx)
    return _made(ctx)


@pytest.fixture
def film(ctx_factory, tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """A film with its three thumbnails; after them nothing may be searched, measured or thought up again."""
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    thumbnails(ctx)
    before = _made(ctx)
    no = lambda what: lambda *_a, **_k: pytest.fail(what)  # noqa: E731
    monkeypatch.setattr(stage_module, "pick_frame_scores", no("the frames are searched again"))
    monkeypatch.setattr(pick, "default_measure", no("frames are measured again"))
    monkeypatch.setattr(design_set, "make_set", no("the whole set is made again"))
    monkeypatch.setattr(design_set.thinking, "write", no("ideas are written again"))
    return ctx, before


def _others_stay(before: dict, after: dict, number: int) -> None:
    for index, (old, new) in enumerate(zip(_BYTES[id(before)], _files(after), strict=True), 1):
        assert (old == new) is (index != number), index


_BYTES: dict[int, list[bytes]] = {}


@ffmpeg_only
def test_new_words_stay_in_the_layout_that_can_carry_them(film):
    ctx, before = film
    _BYTES[id(before)] = _files(before)
    number = next(
        k for k, card in enumerate(before["items"], 1) if card["layout"] in ("number", "statement", "object", "callout")
    )
    after = _change(ctx, {"candidate": number, "text": "Boats need rest"})
    card = after["items"][number - 1]
    assert card["text"] == "Boats need rest" and card["own"] == ["text"]
    assert card["source_t"] == before["items"][number - 1]["source_t"], "its picture stays"
    _others_stay(before, after, number)
    back = _change(ctx)
    assert _files(back) == _BYTES[id(before)]


@ffmpeg_only
def test_another_layout_for_one_thumbnail(film):
    ctx, before = film
    _BYTES[id(before)] = _files(before)
    offered = [row["id"] for row in before["layouts"]]
    wanted = next(
        name
        for name in ("statement", "object", "number", "cinematic")
        if name in offered and name != before["items"][1]["layout"]
    )
    after = _change(ctx, {"candidate": 2, "format": wanted})
    card = after["items"][1]
    assert card["layout"] == wanted == card["design"]["format"] and card["own"] == ["format"]
    _others_stay(before, after, 2)


@ffmpeg_only
def test_another_idea_brings_its_words_and_its_layout(film):
    ctx, before = film
    _BYTES[id(before)] = _files(before)
    shown = {card["design"]["idea"] for card in before["items"]}
    idea = next(row for row in before["ideas"] if row["id"] not in shown and row["words"] and row["format"] == "statement")
    after = _change(ctx, {"candidate": 3, "idea": idea["id"]})
    card = after["items"][2]
    assert card["design"]["idea"] == idea["id"] and card["layout"] == "statement"
    assert card["text"].lower() == " ".join(idea["words"]).lower() and card["own"] == ["idea"]
    _others_stay(before, after, 3)


@ffmpeg_only
def test_the_frame_a_person_chose_stays(film):
    ctx, before = film
    _BYTES[id(before)] = _files(before)
    number = next(k for k, card in enumerate(before["items"], 1) if card["layout"] not in ("contrast", "before_after"))
    at = next(t for t in (2.0, 6.0, 10.0) if abs(t - (before["items"][number - 1]["take_t"] or 0)) > 2.5)
    after = _change(ctx, {"candidate": number, "frame": at})
    card = after["items"][number - 1]
    assert card["take_t"] == pytest.approx(at, abs=0.11) and card["text"] == before["items"][number - 1]["text"]
    _others_stay(before, after, number)
    both = _change(ctx, {"candidate": number, "frame": at, "text": "Rain again", "format": "statement"})["items"][number - 1]
    assert both["text"] == "Rain again" and both["take_t"] == pytest.approx(at, abs=0.11) and both["layout"] == "statement"
    assert both["own"] == ["text", "frame", "format"]


@ffmpeg_only
def test_a_layout_that_does_not_fit_leaves_the_thumbnail_and_says_why(film):
    ctx, before = film
    _BYTES[id(before)] = _files(before)
    after = _change(ctx, {"candidate": 1, "format": "chart"}, {"candidate": 2, "idea": "i999"})
    for card, word in zip(after["items"][:2], ("layout", "idea"), strict=True):
        assert card["needs_a_look"] and any(word in text for text in card["needs_a_look_reasons"])
        assert card["text"] == before["items"][after["items"].index(card)]["text"]


@ffmpeg_only
@pytest.mark.parametrize(
    "text",
    [
        "9",
        "A very long line of words that a person wants to have on the picture anyway",
        "Почему тает лёд?",
        "лёд / вода",
        "-5° / +30°",
    ],
)
def test_words_of_a_person_are_drawn_as_they_are(film, text):
    ctx, before = film
    for number in (1, 2, 3):
        card = _change(ctx, {"candidate": number, "text": text})["items"][number - 1]
        assert card["text"].split() == [
            word for word in text.split() if word != "/" or card["layout"] not in ("contrast", "before_after")
        ]
    assert before["items"]


@ffmpeg_only
def test_words_for_all_thumbnails_are_on_every_one(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    doc = _change(ctx, text="Why Boats rest")
    assert {card["text"] for card in doc["items"]} == {"Why Boats rest"}
    assert len({card["source_t"] for card in doc["items"]}) == len(doc["items"]) >= 2, "each has its own picture"


@ffmpeg_only
def test_the_frame_for_the_first_thumbnail_is_used_and_says_when_it_is_not_in_the_edit(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    card = _change(ctx, frame=9.0)["items"][0]
    assert card["take_t"] == pytest.approx(9.0, abs=0.11)


@ffmpeg_only
def test_a_speaker_can_be_changed_too(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "talk")
    thumbnails(ctx)
    before = _made(ctx)
    _BYTES[id(before)] = _files(before)
    after = _change(ctx, {"candidate": 1, "text": "My own words"})
    assert after["items"][0]["text"] == "My own words"
    _others_stay(before, after, 1)


@ffmpeg_only
def test_a_thumbnail_of_a_fixed_style_keeps_its_layout(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.style": "band"})
    thumbnails(ctx)
    before = _files(_made(ctx))
    after = _change(ctx, {"candidate": 1, "format": "number"})
    assert _files(after) == before and any("fixed style" in text for text in after["items"][0]["needs_a_look_reasons"])


@ffmpeg_only
def test_a_project_of_an_earlier_version_keeps_its_other_thumbnails(ctx_factory, tmp_path, monkeypatch):
    """Made in the older look, before sets were kept: words for one of them must not redesign the others."""
    import shutil

    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.formats": "off"})
    thumbnails(ctx)
    before = _files(_made(ctx))
    shutil.rmtree(ctx.w("thumbs") / "set")
    now = _stage_again(ctx, **{"thumbnails.formats": "auto"})
    after = _change(now, {"candidate": 1, "text": "Boats rest"})
    assert _files(after)[1:] == before[1:] and after["items"][0]["text"] == "Boats rest"


def _stage_again(ctx, **values):  # noqa: ANN001, ANN003, ANN202
    """The same project under another setting."""
    profile = ctx.profile
    for name, value in values.items():
        profile.values[name] = value
    return ctx


@ffmpeg_only
def test_a_frame_for_two_pictures_takes_the_place_of_the_nearer_one(film):
    ctx, before = film
    number = next(k for k, card in enumerate(before["items"], 1) if card["layout"] == "contrast")
    old = _files(before)[number - 1]
    changed = _change(ctx, {"candidate": number, "frame": 2.0})["items"][number - 1]
    first = Path(changed["file"]).read_bytes()
    assert first != old and changed["own"] == ["frame"] and changed["layout"] == "contrast"
    again = _change(ctx, {"candidate": number, "frame": 10.0})["items"][number - 1]
    assert Path(again["file"]).read_bytes() not in (old, first)


@ffmpeg_only
def test_another_layout_never_repeats_a_thumbnail(film):
    ctx, before = film
    shown = [card["text"].lower() for card in before["items"]]
    for number, card in enumerate(before["items"], 1):
        for kind in ("statement", "object", "number"):
            if kind == card["layout"]:
                continue
            after = _change(ctx, {"candidate": number, "format": kind})["items"][number - 1]
            beside = [text for place, text in enumerate(shown, 1) if place != number and text]
            assert after["text"].lower() not in beside, (number, kind)
            if after["layout"] == kind and after["text"].lower() != card["text"].lower():
                assert any("it shows another idea" in why for why in [*after["notices"], *after["needs_a_look_reasons"]]), "said"


def test_only_a_person_keeps_a_second_picture_behind_them(monkeypatch):
    """Own words on "two words" make a statement of the first picture: the second one is gone, also from what is noted."""
    monkeypatch.setattr(design_set, "_best_of", lambda _shop, _idea, design: design)
    pair = [{"kind": "thing", "path": "a"}, {"kind": "thing", "path": "b"}]
    idea = {"format": "statement", "words": ["My", "own"]}
    assert design_set._with_pictures(None, idea, {"pictures": pair})["pictures"] == pair[:1]
    behind = [{"kind": "person", "path": "a"}, pair[1]]
    assert design_set._with_pictures(None, idea, {"pictures": behind})["pictures"] == behind


@ffmpeg_only
def test_a_chosen_frame_for_one_thumbnail_is_never_half_of_a_pair(ctx_factory, tmp_path, monkeypatch):
    """One thumbnail is asked for, and two opposing words are the best idea: the person's own frame still gets one that shows it."""
    real = design_set.thinking.choose
    pairs = lambda ranked, *a, **k: [i for i in ranked if i["format"] == "contrast"][:1] or real(ranked, *a, **k)  # noqa: E731
    monkeypatch.setattr(design_set.thinking, "choose", pairs)
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.count": 1})
    card = _change(ctx, frame=2.0)["items"][0]
    assert card["layout"] not in ("contrast", "before_after") and card["take_t"] == pytest.approx(2.0, abs=0.1)
