"""What a person typed or chose for a thumbnail: drawn as it is or refused with the reason, and never at the cost of the
other thumbnails (#1075)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.artifacts import write_artifact
from rushes.stages import thumbnails as stage
from rushes.thumbs import keep, own
from rushes.thumbs.creative import CreativeResult
from rushes.util import jsave

from .test_thumbs import _CONCEPTS, _stage_ctx, _staged_run, _three_scenes, ffmpeg_only

STYLES = ["face", "band", "poster", "staged"]
WORDS = ("SNOW", "RAIN", "WIND", "HAIL", "FROST", "STORM", "CLOUD", "FLOOD", "HEAT", "FOG", "DUST", "SMOKE")


def _edit(ctx, thumbnail: dict | None) -> None:  # noqa: ANN001
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": thumbnail} if thumbnail else {})


def _doc(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text(encoding="utf-8"))


def _files(ctx) -> list[tuple[bytes, bytes]]:  # noqa: ANN001
    """The picture and the brief of every thumbnail."""
    return [(Path(card["file"]).read_bytes(), Path(card["brief"]).read_bytes()) for card in _doc(ctx)["items"]]


def _made(ctx_factory, tmp_path, monkeypatch, style: str, ready=None, **values):  # noqa: ANN001, ANN003, ANN202
    """A finished set of three. A model that is asked again writes other words, so a set made anew is never the same.
    ``ready`` changes the project before the thumbnails are made."""
    if style == "staged":
        ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS)[3]
    else:
        ctx = _stage_ctx(ctx_factory, tmp_path, face=style == "face", **{"thumbnails.style": style, **values})
        _three_scenes(ctx.take / "take.mp4")
    words = iter(WORDS * 9)

    def write(_cfg, _request):  # noqa: ANN001, ANN202
        line = {"text": f"{next(words)} FELL", "emphasis": True, "color": "white"}
        brief = {"schema": "rushes.thumb-creative/2", "plate_topic": None, "lines": [line], "claim": "", "panel": None}
        return CreativeResult({**brief, "subject_side": "right", "plate": "procedural", "mood": "warm"}, "local")

    monkeypatch.setattr(stage, "write_creative", write)
    if ready:
        ready(ctx)
    if style != "staged":
        ctx._shared["tool_ready"] = {"a local scene model": (False, "")}  # noqa: SLF001 - a whole run knows its tools
        stage.thumbnails(ctx)
        ctx._shared.pop("tool_ready")  # noqa: SLF001 - `--only thumbnails` does not
    assert len(_doc(ctx)["items"]) == 3
    return ctx


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_one_change_after_another_a_stop_and_an_undo_leave_the_others(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first = _files(ctx)

    def changed(edit: dict | None, *numbers: int) -> list:
        _edit(ctx, edit)
        stage.thumbnails(ctx)
        now = _files(ctx)
        assert [n for n in (1, 2, 3) if now[n - 1] != first[n - 1]] == list(numbers)
        return now

    two = {"candidate": 2, "text": "Ice melts"}
    second = changed({"candidates": [two]}, 2)[1]
    now = changed({"candidates": [two, {"candidate": 3, "text": "Trees burn"}]}, 2, 3)
    assert now[1] == second, "the second is the same picture after a change to the third"
    # words for all of them, stopped in the middle, and taken back
    _edit(ctx, {"text": "Same words"})
    with monkeypatch.context() as stopped:
        stopped.setattr(stage, "_make", _stop)
        with pytest.raises(KeyboardInterrupt):
            stage.thumbnails(ctx)
    assert changed({"candidates": [two]}, 2)[1] == second
    # and finished, and taken back
    _edit(ctx, {"text": "Same words"})
    stage.thumbnails(ctx)
    assert {card["text"] for card in _doc(ctx)["items"]} == {"Same words"}
    assert changed({"candidates": [two]}, 2)[1] == second
    changed({"candidates": [{"candidate": 1, "text": "Seas rise"}]}, 1)
    assert changed(None) == first


def _stop(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
    raise KeyboardInterrupt


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_words_for_all_that_are_taken_back_bring_the_earlier_set_back(ctx_factory, tmp_path, monkeypatch, style):
    """A run of this step alone does not know the tools the whole run found, and made the set again instead."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first = _files(ctx)
    for text, name in (("Same words", "_make"), ("Other words", "save_set")):
        _edit(ctx, {"text": text})
        with monkeypatch.context() as stopped:  # a run that is stopped in the middle counts as well
            stopped.setattr(stage, name, _stop)
            with pytest.raises(KeyboardInterrupt):
                stage.thumbnails(ctx)
        _edit(ctx, None)
        stage.thumbnails(ctx)
        assert _files(ctx) == first
        _edit(ctx, {"text": text})
        stage.thumbnails(ctx)
        assert {card["text"] for card in _doc(ctx)["items"]} == {text}
    _edit(ctx, None)
    for _again in range(2):
        stage.thumbnails(ctx)
        assert _files(ctx) == first


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_a_rebuild_stopped_half_way_never_takes_a_file_a_later_change_needs(ctx_factory, tmp_path, monkeypatch, style):
    """The rebuild had written over or removed the pictures the kept set was made of."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first = _files(ctx)
    _edit(ctx, {"candidates": [{"candidate": 1, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    wanted = _files(ctx)[0][0]
    real = stage.Image.Image.save
    _edit(ctx, {"text": "Same words"})
    with monkeypatch.context() as stopped:

        def save(image, where, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
            if "thumbnail_2" in str(where):
                raise KeyboardInterrupt
            return real(image, where, *a, **k)

        stopped.setattr(Image.Image, "save", save)
        with pytest.raises(KeyboardInterrupt):
            stage.thumbnails(ctx)
    for old in (ctx.w("thumbs")).glob("*.png"):
        Image.new("RGB", (64, 36), "red").save(old)
    _edit(ctx, {"candidates": [{"candidate": 1, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert now[1:] == first[1:] and _doc(ctx)["items"][0]["text"] == "Ice melts"
    assert now[0][0] == wanted, "the changed one is made of the kept pictures, not of the ones that were painted red"


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_undo_through_the_run_brings_every_thumbnail_back(ctx_factory, tmp_path, monkeypatch, style):
    """A run keeps results by the files it wrote. What it only left in place was missing from an undone change."""
    from rushes.pipeline import load_stages, run_stage

    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    st = load_stages()["thumbnails"]

    def run(edit: dict | None) -> list:
        _edit(ctx, edit)
        assert run_stage(ctx, st)
        return _files(ctx)

    first = run(None)
    second = run({"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    assert run({"text": "Same words"}) != second
    assert run({"candidates": [{"candidate": 2, "text": "Ice melts"}]}) == second
    third = run({"candidates": [{"candidate": 3, "text": "Trees burn"}]})
    assert third[:2] == first[:2]
    assert run(None) == first
    for frame in _doc(ctx)["frames"]:
        assert (ctx.outdir / frame["picture"]).is_file()


@ffmpeg_only
def test_another_machine_state_never_makes_the_others_again(ctx_factory, tmp_path, monkeypatch):
    """A scene model or a matte engine that comes or goes between two changes is no change of the person's."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "face")
    first = _files(ctx)
    monkeypatch.setattr(stage, "image_ready", lambda *_a, **_k: ("local:new", []))
    monkeypatch.setattr(stage, "_matte_fp_file", lambda c: _other_matte(c))
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert now[0] == first[0] and now[2] == first[2] and now[1] != first[1]


def _other_matte(ctx) -> Path:  # noqa: ANN001
    path = ctx.w(stage.MATTE_FP)
    path.write_text("another engine\n", encoding="utf-8")
    return path


TYPED = [
    "Why rivers dry up",
    "We were wrong about the ice",
    "Do not buy this phone before June comes",
    "CAFÉ OLÉ",
    "Straße nach Łódź: ñ, ő & İ",
    "Почему тает лёд?",
    "Γιατί λιώνει ο πάγος",
    "5*4 = 20 (*really*)",
    "“Don’t” – 50 % off…",
    "a b c d e f g h i j k l m n o p q r s t u v w x y z a b c d e f g h i j k l m n",
    "W" * own.MOST_LETTERS,
]


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_typed_words_are_drawn_letter_for_letter(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    drawn: list[str] = []
    real = ImageDraw.ImageDraw.text

    def text(self, xy, said, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        drawn.append(said)
        return real(self, xy, said, *a, **k)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)
    for typed in TYPED:
        drawn.clear()
        _edit(ctx, {"candidates": [{"candidate": 1, "text": typed}]})
        stage.thumbnails(ctx)
        card = _doc(ctx)["items"][0]
        assert card["text"] == typed and card["own"] == ["text"]
        assert "".join(typed.split()) in "".join("".join(drawn).split()) or _by_line(typed, drawn), (typed, drawn)


def _by_line(typed: str, drawn: list[str]) -> bool:
    """Every word was drawn whole (a line may be drawn several times: glow, edge, fill)."""
    return all(any(word in said.split() for said in drawn) for word in typed.split())


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_words_for_all_and_another_frame_keep_the_typed_letters(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    _edit(ctx, {"text": "We were *wrong* about the ice"})
    stage.thumbnails(ctx)
    assert {card["text"] for card in _doc(ctx)["items"]} == {"We were *wrong* about the ice"}
    before = _files(ctx)
    last = len(before)  # without its scene model the staged take has one picture to show
    _edit(ctx, {"text": "We were *wrong* about the ice", "candidates": [{"candidate": last, "frame": 1.3}]})
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert _doc(ctx)["items"][-1]["text"] == "We were *wrong* about the ice" and _doc(ctx)["items"][-1]["source_t"] == 1.3
    assert now[:-1] == before[:-1] and now[-1] != before[-1]


def test_each_brief_has_the_number_of_its_thumbnail(tmp_path):
    """The best one is put first and a weak one left out: a change to one wrote over the brief of another."""
    cards = []
    for name in ("brief_3", "staged_1", "brief_2"):
        (tmp_path / f"{name}.json").write_text(name)
        cards.append({"brief": str(tmp_path / f"{name}.json")})
    (tmp_path / "brief_4.json").write_text("of the one that was left out")
    stage._number_briefs(cards, tmp_path)  # noqa: SLF001
    names = [Path(card["brief"]).name for card in cards]
    assert names == ["brief_1.json", "staged_2.json", "brief_3.json"]
    assert [Path(card["brief"]).read_text() for card in cards] == ["brief_3", "staged_1", "brief_2"]
    assert sorted(p.name for p in tmp_path.glob("*.json")) == sorted(names)


@pytest.mark.parametrize("size", [(1280, 720), (1080, 1920)])
@pytest.mark.parametrize("look", ["band", "bold", "outline", "thin", "beside", "staged", "staged beside"])
def test_no_letter_leaves_the_picture(look, size):
    """Long words get smaller or go on more lines. They are never cut at the edge."""
    from rushes.thumbs.band import render_band
    from rushes.thumbs.poster import render_poster
    from rushes.thumbs.staged import type_layer

    frame = np.full((size[1], size[0], 3), 90, np.uint8)
    for typed in (
        "Why rivers dry up",
        TYPED[-1],
        TYPED[-2],
        "Do not buy this phone before June comes, wait for the next one in the autumn",
    ):
        if look.startswith("staged"):
            width = 0.9 if look == "staged" else 0.45
            box = (size[0] * 0.05, size[1] * 0.06, size[0] * width, size[1] * 0.27)
            _canvas, mask, metrics = type_layer(np.full((size[1], size[0], 3), 0.4, np.float32), typed, box)
            assert " ".join(metrics["lines"]) == typed
            assert not mask[:, -2:].any() and not mask[:, :2].any() and not mask[-2:].any() and not mask[:2].any()
            assert np.nonzero(mask.any(axis=0))[0].max() <= box[0] + box[2] + 2
            continue
        words = typed.split()
        if look == "band":
            made = render_band(frame, size, words, set(), ocr=False, exact=True)
        else:
            side = (
                {"position": "side", "faces": [[size[0] * 0.55, size[1] * 0.1, size[0] * 0.4, size[1] * 0.8]]}
                if look == "beside"
                else {}
            )
            made = render_poster(frame, size, words, set(), look="bold" if side else look, ocr=False, exact=True, **side)
        plain = (render_band if look == "band" else render_poster)(frame, size, [], set(), ocr=False).image
        assert made.brief["text"]["words"] == words
        ink = np.asarray(made.image, int).max(axis=2) - np.asarray(plain, int).max(axis=2) > 60
        assert ink.any() and not ink[:, :3].any() and not ink[:, -3:].any() and not ink[:3].any() and not ink[-3:].any()


def test_letters_no_font_here_draws_are_named(monkeypatch):
    own._choice.cache_clear()  # noqa: SLF001
    monkeypatch.setattr("rushes.fonts._candidates", lambda *_a: ())
    assert own.letters_missing("Why 氷 melts 氷") == ["氷"]
    assert own.letters_missing("Почему Ł é e\u0301 ‘’ €") == []
    why = own.words_fault("Why 氷 melts")
    assert why and "氷" in why
    assert own.words_fault("a" * (own.MOST_LETTERS + 1)) and own.words_fault("fine") is None
    assert "private" in (own.words_fault("mail me@example.org") or "")


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_words_that_cannot_be_drawn_leave_the_thumbnail_and_say_why(ctx_factory, tmp_path, monkeypatch, style):
    """edits.json can be written by hand: nothing was refused before."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first = _files(ctx)
    monkeypatch.setattr("rushes.fonts._candidates", lambda *_a: ())
    for edit in (
        {"candidates": [{"candidate": 2, "text": "氷"}]},
        {"text": "氷"},
        {"candidates": [{"candidate": 2, "text": "a@b.org"}]},
    ):
        _edit(ctx, edit)
        stage.thumbnails(ctx)
        assert _files(ctx) == first
        card = _doc(ctx)["items"][1]
        assert card["needs_a_look"] and any("your words" in why for why in card["needs_a_look_reasons"]) and "own" not in card


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_a_moment_past_the_end_keeps_the_old_picture_and_the_next_change_works(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first = _files(ctx)
    _edit(ctx, {"candidates": [{"candidate": 2, "frame": 5999.0}]})
    stage.thumbnails(ctx)
    assert _files(ctx) == first
    assert any("ends at 0:12" in why for why in _doc(ctx)["items"][1]["needs_a_look_reasons"])
    _edit(ctx, {"candidates": [{"candidate": 2, "frame": 5999.0, "text": "Ice melts"}], "frame": 7000})
    stage.thumbnails(ctx)
    assert _doc(ctx)["items"][1]["text"] == "Ice melts" and _files(ctx)[0] == first[0]


@ffmpeg_only
def test_the_very_last_moment_is_the_last_picture(ctx_factory, tmp_path, monkeypatch):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    for at in (12.0, 11.97):
        _edit(ctx, {"candidates": [{"candidate": 2, "frame": at}]})
        stage.thumbnails(ctx)
        assert 11 < _doc(ctx)["items"][1]["take_t"] <= 12 and _doc(ctx)["items"][1]["own"] == ["frame"]


@ffmpeg_only
@pytest.mark.parametrize(
    "text", ["[]", "{}", "null", "3", '{"key": 1}', "{", '{"key": "KEY", "doc": []}', '{"key": "KEY", "doc": {"items": [1]}}']
)
def test_a_kept_file_that_is_not_one_counts_as_missing(tmp_path, text):
    folder = tmp_path / "set" / "KEY"
    folder.mkdir(parents=True)
    (folder / "set.json").write_text(text)
    assert keep.load_set(tmp_path, "KEY") is None
    measured = keep.Measured(tmp_path)
    measured.folder.mkdir()
    (measured.folder / "frames-k.json").write_text(text)
    assert measured.known("frames", "k") is None and measured.ask("frames", "k", lambda: 7) == 7
    assert measured.known("frames", "k") == 7


@ffmpeg_only
def test_a_file_another_program_holds_open_does_not_stop_the_step(ctx_factory, tmp_path, monkeypatch):
    """On Windows a picture somebody looks at cannot be deleted."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    real = Path.unlink

    def held(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self.name == "thumbnail_3.jpg":
            raise PermissionError(13, "in use")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", held)
    _edit(ctx, {"text": "Ice melts"})
    stage.thumbnails(ctx)
    assert {card["text"] for card in _doc(ctx)["items"]} == {"Ice melts"}


@ffmpeg_only
@pytest.mark.parametrize("style", ["band", "poster"])
def test_typed_words_stay_even_over_a_face_and_the_card_says_so(ctx_factory, tmp_path, monkeypatch, style):
    from rushes.thumbs import cutout

    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    monkeypatch.setattr(cutout, "detect_faces", lambda _image: [[0.05, 0.02, 0.9, 0.96, 0.99]])
    _edit(ctx, {"candidates": [{"candidate": 1, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    card = _doc(ctx)["items"][0]
    assert card["text"] == "Ice melts" and card["needs_a_look"] and any("face" in why for why in card["needs_a_look_reasons"])


@ffmpeg_only
def test_a_scene_without_words_is_not_weak_for_having_none(ctx_factory, tmp_path, monkeypatch):
    """Its only feed-size part was "number of words": 0. Whether it was dropped hung on the edge of a cut-out."""
    real = stage._broken  # noqa: SLF001
    halo = "the edge of the cut-out is not clean"
    monkeypatch.setattr(stage, "_broken", lambda card: halo if card.get("cutout") and not card["text"] else real(card))
    cards, _, _, _ = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS, **{"scan.words": ["^thumbnail uses fallback$"]})
    assert [card["text"] for card in cards] == ["", "thumbnail uses frames", "thumbnail uses layouts"]


@ffmpeg_only
@pytest.mark.parametrize("style", STYLES)
def test_a_project_without_a_kept_set_keeps_the_others(ctx_factory, tmp_path, monkeypatch, style):
    """An older version made the thumbnails, or the kept set is damaged: the first change made all of them again."""
    import shutil

    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    first, texts = _files(ctx), [card["text"] for card in _doc(ctx)["items"]]
    shutil.rmtree(ctx.w("thumbs") / "set")
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    with monkeypatch.context() as stopped:
        stopped.setattr(stage, "save_set", _stop)
        with pytest.raises(KeyboardInterrupt):
            stage.thumbnails(ctx)
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert len(now) == 3 and now[0] == first[0] and now[2] == first[2] and _doc(ctx)["items"][1]["text"] == "Ice melts"
    _edit(ctx, {"candidates": [{"candidate": 3, "text": "Trees burn"}]})
    stage.thumbnails(ctx)
    assert _files(ctx)[:2] == first[:2] and _doc(ctx)["items"][2]["text"] == "Trees burn"
    _edit(ctx, None)
    stage.thumbnails(ctx)
    assert _files(ctx) == first and [card["text"] for card in _doc(ctx)["items"]] == texts


@ffmpeg_only
@pytest.mark.parametrize("damage", ["empty", "half", "recipes"])
def test_a_damaged_set_never_goes_over_good_files(ctx_factory, tmp_path, monkeypatch, damage):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first = _files(ctx)
    (folder,) = (ctx.w("thumbs") / "set").iterdir()
    if damage == "recipes":
        text = json.loads((folder / "set.json").read_text())
        text["kept"]["recipes"][1] = {}
        (folder / "set.json").write_text(json.dumps(text))
    else:
        content = (folder / "thumbnail_1.jpg").read_bytes()
        (folder / "thumbnail_1.jpg").write_bytes(content[: len(content) // 2 if damage == "half" else 0])
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert now[0] == first[0] and now[2] == first[2] and now[1] != first[1]


@ffmpeg_only
def test_another_style_makes_all_of_them_again(ctx_factory, tmp_path, monkeypatch):
    """What was there before is kept only while the same is asked."""
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first = _files(ctx)
    ctx.profile.values["thumbnails.poster.look"] = "outline"
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    assert all(a != b for a, b in zip(_files(ctx), first, strict=True))


@ffmpeg_only
@pytest.mark.parametrize("asked", ["style", "count", "size", "text taken back"])
def test_a_project_without_a_set_follows_what_is_asked_of_all(ctx_factory, tmp_path, monkeypatch, asked):
    import shutil

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    if asked == "text taken back":
        _edit(ctx, {"text": "Old words"})
        stage.thumbnails(ctx)
    first = _files(ctx)
    values = {"style": {"style": "band"}, "count": {"count": 1}, "size": {"width": 640, "height": 360}}.get(asked, {})
    ctx.profile.values.update({f"thumbnails.{name}": value for name, value in values.items()})
    for changes in (None, {"candidates": [{"candidate": 1, "text": "Ice melts"}]}):
        if asked == "text taken back" and changes:
            break
        shutil.rmtree(ctx.w("thumbs") / "set")
        _edit(ctx, changes)
        stage.thumbnails(ctx)
        cards = _doc(ctx)["items"]
        assert not {content for content, _brief in first} & {content for content, _brief in _files(ctx)}
        assert len(cards) == (1 if asked == "count" else 3) and "Old words" not in {card["text"] for card in cards}


@ffmpeg_only
def test_a_change_taken_back_on_a_damaged_set_keeps_the_others(ctx_factory, tmp_path, monkeypatch):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first = _files(ctx)
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    (folder,) = (ctx.w("thumbs") / "set").iterdir()
    (folder / "thumbnail_1.jpg").write_bytes(b"")
    (folder / "used.json").write_text('{"machines": 5}')
    second = _files(ctx)[1]
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}, {"candidate": 3, "text": "Trees burn"}]})
    stage.thumbnails(ctx)
    assert _files(ctx)[:2] == [first[0], second], "the second keeps its change and its picture"
    for damaged in (ctx.w("thumbs") / "set").glob("*/thumbnail_1.jpg"):
        damaged.write_bytes(b"")
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    for damaged in (ctx.w("thumbs") / "set").glob("*/thumbnail_1.jpg"):
        damaged.write_bytes(b"")
    _edit(ctx, None)
    stage.thumbnails(ctx)
    assert _files(ctx)[0] == first[0]


@ffmpeg_only
@pytest.mark.parametrize("changed", ["remote", "accel", "timeout", "copied"])
def test_a_worker_a_model_or_a_copied_recording_makes_nothing_again(ctx_factory, tmp_path, monkeypatch, changed):
    import os

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "band")
    first = _files(ctx)
    values = {
        "remote": ("hardware.remote", "http://127.0.0.1:9"),
        "accel": ("hardware.accel", "none"),
        "timeout": ("llm.timeout_s", 7),
    }
    if changed == "copied":
        os.utime(ctx.take / "take.mp4", (1, 1))
    else:
        ctx.profile.values[values[changed][0]] = values[changed][1]
    monkeypatch.setattr(stage, "_finished_before", lambda *_a: {})
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    now = _files(ctx)
    assert now[0] == first[0] and now[2] == first[2] and now[1] != first[1]


def test_signs_nobody_can_see_or_draw_are_never_dropped_in_silence(monkeypatch):
    from rushes import fonts

    monkeypatch.setattr(fonts, "_candidates", lambda *_a: ())
    own._choice.cache_clear()  # noqa: SLF001
    fonts.covering_font.cache_clear()
    for text, sign in (
        ("Buy \uf8ff now", "U+F8FF"),
        ("ice \ud83d", "U+D83D"),
        ("سورة \u06dd", "U+06DD"),
        ("a \u0378", "U+0378"),
        ("v\u20dd", "U+20DD"),
    ):
        assert sign in (own.words_fault(text) or ""), text
    for text in ("\u200d", "\u3164", "\u2800", "\u200b"):
        assert "can be seen" in (own.words_fault(text) or "")
    assert own.words_fault("Save ⅓ now") is None
    inter = Path(own.__file__).parents[1] / "data" / "fonts" / "Inter-700.woff2"
    assert own.font_for("Save ⅓ now", inter) == own.ANTON, "a scene is set in Inter, which lacks this sign"
    assert own.moment_fault(1e308, 0, 12) and own.moment_fault(10**400, 0, 12)
    own._choice.cache_clear()  # noqa: SLF001
    fonts.covering_font.cache_clear()


@ffmpeg_only
def test_a_scene_without_a_speaker_says_that_it_shows_no_frame(ctx_factory, tmp_path, monkeypatch):
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "staged")
    first = _files(ctx)
    _edit(ctx, {"candidates": [{"candidate": 2, "frame": 6.1}]})
    stage.thumbnails(ctx)
    card = _doc(ctx)["items"][1]
    assert _files(ctx) == first and "own" not in card and stage.NO_PICTURE in card["needs_a_look_reasons"]


@ffmpeg_only
def test_new_words_keep_the_speaker_of_a_repeated_scene(ctx_factory, tmp_path, monkeypatch):
    def unavailable(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise ValueError("plate unavailable")

    monkeypatch.setattr(stage, "_offered_assets", unavailable)
    cards, _, _, ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, [{**_CONCEPTS[0], "person": "none"}])
    assert cards[1]["cutout"] and cards[1]["source_t"] is not None
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    card = _doc(ctx)["items"][1]
    assert card["text"] == "Ice melts" and card["cutout"] and card["source_t"] == cards[1]["source_t"]


@pytest.mark.parametrize("style", ["band", "poster", "staged", "face"])
def test_letters_of_another_alphabet_are_real_letters(style):
    """Every letter looks different from the box that stands for a letter the font lacks."""
    from rushes.thumbs import assemble, band, poster, staged

    text = "Почему тает лёд"
    if style == "band":
        path = band.render_band(np.zeros((720, 1280, 3), np.uint8), (1280, 720), text.split(), set(), ocr=False, exact=True)
        used = path.brief["text"]["font"]
    elif style == "poster":
        path = poster.render_poster(np.zeros((720, 1280, 3), np.uint8), (1280, 720), text.split(), set(), ocr=False, exact=True)
        used = path.brief["text"]["font"]
    elif style == "staged":
        used = Path(staged._font(40, text).path).name  # noqa: SLF001
    else:
        lines = [{"text": text, "emphasis": True}]
        used = Path(assemble._headline(lines, "left", (1280, 720))[0]["lines"][0]["font"]).name  # noqa: SLF001
    from rushes import fonts

    assert used == fonts.BOLD.name and all(fonts.supports(fonts.BOLD, c) for c in text if c != " ")
    assert not any(fonts.supports(own.ANTON, c) for c in text if c != " ")


def test_titles_and_fixed_profile_words_keep_their_letters():
    from rushes.thumbs.band import fallback_headlines, headline_words

    assert headline_words([], "Café *Olé* für Łódź: größer", max_words=3) == (["CAFÉ", "OLÉ", "FÜR", "ŁÓDŹ:", "GRÖßER"], {1})
    assert headline_words([{"text": "L’été à Zürich", "emphasis": True}])[0] == ["L'ÉTÉ", "À", "ZÜRICH"]
    assert fallback_headlines([], "Почему тает лёд?")[0][0] == ["ПОЧЕМУ", "ТАЕТ", "ЛЁД?"]


@ffmpeg_only
def test_a_set_put_in_another_order_keeps_every_brief_through_a_change(ctx_factory, tmp_path, monkeypatch):
    real = stage._readable_first  # noqa: SLF001

    def last_first(cards):  # noqa: ANN001, ANN202
        real(cards)
        for card, name in zip(cards, [Path(c["brief"]) for c in reversed(cards)], strict=True):
            card["brief"] = str(name)

    monkeypatch.setattr(stage, "_readable_first", last_first)
    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first = _files(ctx)
    _edit(ctx, {"candidates": [{"candidate": 3, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    assert _files(ctx)[:2] == first[:2]


@ffmpeg_only
def test_a_renamed_project_finds_its_set_again(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import Ctx

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first, old, new = _files(ctx), ctx.take, tmp_path / "renamed"
    old.rename(new)
    here = Ctx(take=new, outdir=new / "_rushes" / "t", profile=ctx.profile)
    for name in ("ingest.json", "edl.json"):  # a run writes the new place of the recording into its files
        path = here.w(name)
        path.write_text(path.read_text(encoding="utf-8").replace(json.dumps(str(old))[1:-1], json.dumps(str(new))[1:-1]))
    _edit(here, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(here)
    now = _files(here)
    assert now[0] == first[0] and now[2] == first[2] and now[1] != first[1]


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_a_changed_thumbnail_still_says_that_it_shows_a_generated_recording(ctx_factory, tmp_path, monkeypatch, style):
    from rushes import made_facts

    monkeypatch.setattr(made_facts, "pictures_of", lambda *_a: made_facts.Facts(found={"the recording": "clip"}))
    ctx = _made(ctx_factory, tmp_path, monkeypatch, style)
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(ctx)
    cards = _doc(ctx)["items"]
    assert cards[1]["text"] == "Ice melts" and [card["generated"] for card in cards] == [True] * 3
    assert [card["sha256"] for card in cards] == [made_facts.sha256_of(Path(card["file"])) for card in cards]


def _with_broll(ctx) -> None:  # noqa: ANN001
    """The files of a b-roll picture as the steps before write them: the made clip lies in the folder of the run, the
    picture it was made of in the project."""
    clip, picture = ctx.w("broll") / "0001.mov", ctx.take / "sea.png"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"clip")
    Image.new("RGB", (64, 36), "blue").save(picture)
    span = {"insert": "sea", "clip_f0": 0, "clip_f1": 30, "out0": 1.0, "out1": 2.0, "clip": str(clip)}
    broll = {"fps": 10, "inserts": {"sea": {"file": str(picture)}}, "spans": [span]}
    jsave(ctx.w("broll.json"), broll)  # as the steps write it: letters as they are


@ffmpeg_only
@pytest.mark.parametrize("recording", ["take.mp4", "raw/take.mp4"])
@pytest.mark.parametrize("how, there", [("copied", "elsewhere"), ("copied", "."), ("renamed", "take-2"), ("renamed", "Größe 氷")])
def test_a_copied_or_renamed_project_with_broll_changes_only_the_one(ctx_factory, tmp_path, monkeypatch, how, there, recording):
    """The clip of a b-roll picture lies in the folder of the run, whose earlier name was not recognised."""
    import shutil

    from rushes.pipeline import Ctx

    def ready(ctx) -> None:  # noqa: ANN001
        (ctx.take / recording).parent.mkdir(exist_ok=True)
        (ctx.take / "take.mp4").rename(ctx.take / recording)
        ingest = json.loads(ctx.w("ingest.json").read_text(encoding="utf-8"))
        ctx.w("ingest.json").write_text(json.dumps({**ingest, "main": str(ctx.take / recording)}), encoding="utf-8")
        _with_broll(ctx)

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster", ready)
    first, new = _files(ctx), ctx.take.parent / there
    if how == "copied":
        shutil.copytree(ctx.take, new, dirs_exist_ok=True)
    else:
        ctx.take.rename(new)
    here = Ctx(take=new, outdir=new / ctx.outdir.relative_to(ctx.take), profile=ctx.profile)
    if how == "renamed":  # a run reads the recording again at its new place; the b-roll clip is there already
        ingest = json.loads(here.w("ingest.json").read_text(encoding="utf-8"))
        here.w("ingest.json").write_text(json.dumps({**ingest, "main": str(new / recording)}), encoding="utf-8")
    _edit(here, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(here)
    now = _files(here)
    assert [n for n in (1, 2, 3) if now[n - 1] != first[n - 1]] == [2]


@ffmpeg_only
def test_a_copy_does_not_depend_on_what_happens_in_the_first_project(ctx_factory, tmp_path, monkeypatch):
    import shutil

    from rushes.pipeline import Ctx

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster", _with_broll)
    first, new = _files(ctx), tmp_path / "copy"
    shutil.copytree(ctx.take, new)
    here = Ctx(take=new, outdir=new / ctx.outdir.relative_to(ctx.take), profile=ctx.profile)
    ingest = json.loads(here.w("ingest.json").read_text(encoding="utf-8"))
    jsave(here.w("ingest.json"), {**ingest, "main": str(new / "take.mp4")})
    for words, clip in (("Ice melts", b"another clip"), ("Seas rise", b"a third one")):
        (ctx.w("broll") / "0001.mov").write_bytes(clip)
        _edit(here, {"candidates": [{"candidate": 2, "text": words}]})
        stage.thumbnails(here)
        now = _files(here)
        assert [n for n in (1, 2, 3) if now[n - 1] != first[n - 1]] == [2]


@ffmpeg_only
def test_another_projects_file_and_another_folder_are_no_copy(ctx_factory, tmp_path):
    """A clip of another project lies in a folder of the same name, and a recording may be there twice."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster"})
    other = tmp_path / "other"
    keys = []

    def key_with(broll: dict) -> None:
        jsave(ctx.w("broll.json"), {"fps": 10, "inserts": {}, "spans": [], **broll})
        keys.append(stage._set_key(ctx, {}, None)[0])  # noqa: SLF001

    for project, content in ((ctx.outdir, b"mine"), (other / ctx.outdir.relative_to(ctx.take), b"another film")):
        (project / "out").mkdir(parents=True, exist_ok=True)
        (project / "out" / "master.mp4").write_bytes(content)
        key_with({"inserts": {"film": {"file": str(project / "out" / "master.mp4")}}})
    (ctx.take / "raw").mkdir()
    (ctx.take / "raw" / "take.mp4").write_bytes((ctx.take / "take.mp4").read_bytes())
    ingest = json.loads(ctx.w("ingest.json").read_text(encoding="utf-8"))
    jsave(ctx.w("ingest.json"), {**ingest, "main": str(ctx.take / "raw" / "take.mp4")})
    for name in ("sea.png", "raw/sea.png"):
        key_with({"inserts": {"sea": {"file": str(ctx.take / name)}}})
    assert len(set(keys)) == 4


@ffmpeg_only
@pytest.mark.parametrize("kept", [True, False])
def test_a_copied_project_never_writes_into_the_one_it_came_from(ctx_factory, tmp_path, monkeypatch, kept):
    import shutil

    from rushes.pipeline import Ctx

    ctx = _made(ctx_factory, tmp_path, monkeypatch, "poster")
    first = _files(ctx)
    shutil.copytree(ctx.take, tmp_path / "copy")
    here = Ctx(take=tmp_path / "copy", outdir=tmp_path / "copy" / "_rushes" / "t", profile=ctx.profile)
    if not kept:
        shutil.rmtree(here.w("thumbs") / "set")

    def stood(where) -> dict:  # noqa: ANN001
        return {p: p.stat().st_mtime_ns for p in where.outdir.rglob("*") if p.is_file()}

    before = stood(ctx)
    for name in ("thumbnail_1.jpg", "thumbnail_3.jpg"):
        here.o(name).unlink() if kept else None
    _edit(here, {"candidates": [{"candidate": 2, "text": "Ice melts"}]})
    stage.thumbnails(here)
    assert stood(ctx) == before, "the first project is untouched"
    cards = _doc(here)["items"]
    assert all(Path(card[name]).is_relative_to(here.outdir) for card in cards for name in ("file", "brief"))
    assert _files(here)[0] == first[0] and _files(here)[2] == first[2]
