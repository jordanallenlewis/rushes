"""The Shorts a person chooses in edits.json (#1074): exactly that passage, in the order of the finished video, or why not."""

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes import edit_history, shorts_choice
from rushes.artifacts import read_artifact, write_artifact

from .conftest import has_ffmpeg
from .test_shorts import _run_shorts, _take_ctx

SAID = ["Sentence nought.", "Sentence one.", "Sentence two.", "Sentence three.", "Sentence four."]
SENTS = [{"id": i, "t0": 10.0 * i, "t1": 10.0 * i + 8, "text": t} for i, t in enumerate(SAID)]


def edl(order, *, front=(), kept=None) -> dict:
    """An edit that plays the sentences ``order`` one after the other, the copies ``front`` before them."""
    pieces, t = [], 0.0
    for sid, copy in [*((s, True) for s in front), *((s, False) for s in order)]:
        s = SENTS[sid]
        pieces.append({"src0": s["t0"], "src1": s["t1"], "out0": t, "out1": t + 8, "sids": [sid]})
        if copy:
            pieces[-1]["cold_open"] = True
        t += 8
    out = {"pieces": pieces, "kept_sentences": sorted(order if kept is None else kept), "runtime": t}
    return out | ({"cold_open": {"sids": list(front)}} if front else {})


def choose(doc: dict, *ranges) -> list[dict]:
    where = shorts_choice.places(doc, SENTS)
    return shorts_choice.windows([{"from": a, "to": b} for a, b in ranges], where, SENTS)


@pytest.mark.parametrize("doc", [edl([3, 0, 1, 2, 4]), edl([0, 1, 2, 3, 4], front=[3])], ids=["moved", "copied in front"])
def test_a_moved_opening_gets_exactly_the_chosen_passage(doc):
    got = choose(doc, (3, 1), (1, 2))
    assert [(w["t0"], w["t1"]) for w in got] == [(0.0, 24.0), (16.0, 32.0)]
    assert got[0]["text"] == "Sentence three. Sentence nought. Sentence one."
    assert got[1]["text"] == "Sentence one. Sentence two."


def test_a_line_that_plays_twice_makes_the_shorter_passage():
    got = choose(edl([0, 1, 2, 3, 4], front=[3]), (3, 4), (3, 3), (2, 3))
    assert [w["text"] for w in got] == ["Sentence three. Sentence four.", "Sentence three.", "Sentence two. Sentence three."]


def test_what_cannot_be_made_says_why():
    cut, backwards, unknown = choose(edl([3, 0, 1, 4]), (1, 2), (0, 3), (0, 99))
    assert (
        "sentence 2 (“Sentence two.”) is not in the finished video" in cut["message"] and "bring that sentence back" in cut["fix"]
    )
    assert "sentence 0 (“Sentence nought.”) comes after sentence 3" in backwards["message"] and "swap" in backwards["fix"]
    assert "no sentence 99" in unknown["message"]
    assert not any("t0" in w for w in (cut, backwards, unknown))


@given(order=st.permutations(range(5)), a=st.integers(0, 4), b=st.integers(0, 4))
def test_a_passage_starts_and_ends_on_the_chosen_sentences(order, a, b):
    [w] = choose(edl(order), (a, b))
    i, j = order.index(a), order.index(b)
    if i > j:
        assert "comes after" in w["message"]
    else:
        assert (w["t0"], w["t1"]) == (8.0 * i, 8.0 * j + 8) and w["text"] == " ".join(SAID[k] for k in order[i : j + 1])


def test_the_room_around_a_passage_has_no_word_of_its_neighbours():
    words = [[0.0, 4.95, "before"], [5.0, 6.0, "in"], [6.1, 7.0, "after"]]
    assert shorts_choice.room(words, 5.0, 6.0, 0.2, 0.35) == (4.95, 6.1)
    assert shorts_choice.room([[5.0, 6.0, "in"]], 5.0, 6.0, 0.2, 0.35) == (4.8, 6.35)


def _choose(ctx, *ranges) -> None:
    doc = {"schema": "rushes.edits/2", "shorts": [{"from": a, "to": b} for a, b in ranges]}
    (ctx.take / "edits.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_chosen_shorts_are_made_in_that_order_whatever_the_settings_say(tmp_path):
    """One wanted by the style, 8 to 11 s long: two are chosen, both shorter, the later one first; both start on 1."""
    ctx = _take_ctx(tmp_path, fit="crop")
    _choose(ctx, (2, 2), (1, 1), (1, 2))
    items = _run_shorts(ctx)
    assert [(i["from"], i["to"], i["chosen"]) for i in items] == [(2, 2, True), (1, 1, True), (1, 2, True)]
    assert [Path(i["file"]).name for i in items] == ["short_1.mp4", "short_2.mp4", "short_3.mp4"]
    where = {
        p["id"]: p
        for p in shorts_choice.places(
            read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("sentences.json"), "sentences")
        )
    }
    for i in items:
        assert (i["t0"], i["t1"]) == (where[i["from"]]["t0"], where[i["to"]]["t1"])
        assert i["t1"] - i["t0"] <= i["frames"] / 30 + 1 / 30 <= i["t1"] - i["t0"] + 0.2 + 0.35 + 3 / 30
    assert len({i["id"] for i in items}) == 3, "two Shorts from the same sentence are two things to review"


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_moved_opening_and_a_backwards_range_in_the_default_style(tmp_path):
    """The whole step, reframed as every style has it: sentences 2 and 3 open the video. 3 to 0 runs through the seam,
    2 to 3 is in the opening, and 0 to 2 runs backwards: it is left out, never swapped."""
    ctx = _take_ctx(tmp_path)
    doc = read_artifact(ctx.w("edl.json"), "edl")
    (a, b), t = doc["pieces"], 0.0
    pieces = [dict(b), dict(a)]
    for p in pieces:
        long = p["src1"] - p["src0"]
        p |= {"out0": t, "out1": t + long}
        t += long
    write_artifact(ctx.w("edl.json"), "edl", doc | {"pieces": pieces})
    _choose(ctx, (3, 0), (0, 2), (2, 3))
    items = _run_shorts(ctx)
    where = {
        p["id"]: p for p in shorts_choice.places(doc | {"pieces": pieces}, read_artifact(ctx.w("sentences.json"), "sentences"))
    }
    assert where[3]["t1"] <= where[0]["t0"]
    assert [(i["from"], i["to"], i["fit"]) for i in items] == [(3, 0, "reframe"), (2, 3, "reframe")]
    words = shorts_choice.edited_words(ctx.w("words.json").parent, doc | {"pieces": pieces})
    for i in items:
        t0, t1 = where[i["from"]]["t0"], where[i["to"]]["t1"]
        assert (i["t0"], i["t1"]) == (t0, t1) and (ctx.out / i["file"].rsplit("/")[-1]).is_file()
        lo, hi = shorts_choice.room(words, t0, t1, 0.2, 0.35)
        assert abs(i["frames"] / 30 - (min(hi, t) - max(lo, 0))) <= 1.5 / 30, "no word of a neighbour"
    [lost] = json.loads(ctx.o("shorts.json").read_text(encoding="utf-8"))["not_made"]
    assert (lost["from"], lost["to"]) == (0, 2) and "comes after" in lost["message"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_cut_sentence_says_so_and_makes_no_other_short(tmp_path, monkeypatch):
    ctx = _take_ctx(tmp_path, fit="crop")
    doc = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", doc | {"kept_sentences": [0, 2, 3], "cut_sentences": [1]})
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, fix="", **_: said.append((kind, message, fix)))
    _choose(ctx, (0, 1))
    ctx.o("short_1.mp4").write_bytes(b"what Rushes picked before")
    assert _run_shorts(ctx) == [] and not list(ctx.out.glob("short_*.mp4"))
    [(kind, message, fix)] = said
    assert kind == "warning" and "sentence 1 (" in message and "is not in the finished video" in message and fix
    [lost] = json.loads(ctx.o("shorts.json").read_text(encoding="utf-8"))["not_made"]
    assert (lost["from"], lost["to"], lost["message"]) == (0, 1, message)


def test_a_cut_sentence_in_the_middle_is_named():
    """#1074: a range whose sentences were cut says so, also when only one between its first and its last was."""
    [one, clean, many, front] = [
        *choose(edl([0, 2, 3, 4]), (0, 3), (2, 4)),
        *choose(edl([0, 4]), (0, 4)),
        *choose(edl([0, 1, 4], front=[2]), (2, 1)),
    ]
    assert one["note"] == "Sentence 1 (“Sentence one.”) is not in the finished video. The Short goes on without it."
    assert (one["t0"], one["t1"]) == (0.0, 24.0) and one["text"] == "Sentence nought. Sentence two. Sentence three."
    assert many["note"].startswith("3 sentences in between (1, 2 and 3) are not in the finished video.")
    assert "note" not in clean and "note" not in front, "a jump out of the opening leaves nothing out"
    long = [{**SENTS[0], "id": i, "t0": 10.0 * i, "t1": 10.0 * i + 8} for i in range(9)]
    where = [{"id": i, "t0": float(i), "t1": i + 0.5, "text": "x", "opening": False} for i in (0, 8)]
    [w] = shorts_choice.windows([{"from": 0, "to": 8}], where, long)
    assert w["note"].startswith("7 sentences in between (1, 2, 3 and 4 more) are")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_run_says_which_sentence_a_short_goes_on_without(tmp_path):
    ctx = _take_ctx(tmp_path, fit="crop")
    doc = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", doc | {"kept_sentences": [0, 2, 3], "cut_sentences": [1]})
    _choose(ctx, (0, 2), (0, 1))
    [item] = _run_shorts(ctx)
    lost, note = shorts_choice.to_say(ctx.o("shorts.json"))
    assert note == f"Short 0-2: {item['note']}" and "Sentence 1 (" in note and "Fix: " in lost
    assert shorts_choice.to_say(ctx.o("none.json")) == []


@pytest.mark.parametrize("off", ["shorts.count=0", "shorts.enabled=false"])
def test_a_choice_does_not_turn_shorts_back_on(tmp_path, off):
    from rushes.mezzanine import shorts_need_mezzanine
    from rushes.pipeline import Ctx, load_stages, stage_enabled
    from rushes.profiles import load
    from rushes.work_report import work_report

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", overrides=[off]))
    assert "shorts" in work_report(ctx, ["shorts"])["unneeded"] and not shorts_need_mezzanine(ctx)
    _choose(ctx, (0, 1))
    assert "shorts" in work_report(ctx, ["shorts"])["unneeded"] and not shorts_need_mezzanine(ctx)
    assert not stage_enabled(ctx, load_stages()["shorts"])


def test_choosing_is_one_change_that_can_be_undone(tmp_path):
    edits = tmp_path / "edits.json"
    edits.write_text(json.dumps({"schema": "rushes.edits/2", "cut": [7]}))
    two = [{"from": 5, "to": 2}, {"from": 5, "to": 6}]
    assert edit_history.choose_shorts(tmp_path, two, "person")
    assert read_artifact(edits, "edits") == {"schema": "rushes.edits/2", "cut": [7], "shorts": two}
    assert edit_history.choose_shorts(tmp_path, two[::-1], "person")
    assert read_artifact(edits, "edits")["shorts"] == two[::-1], "the order is the order of the Shorts"
    edit_history.act(tmp_path, "undo", by="person")
    assert read_artifact(edits, "edits")["shorts"] == two
    assert edit_history.choose_shorts(tmp_path, [], "person")
    assert not read_artifact(edits, "edits").get("shorts") and read_artifact(edits, "edits")["cut"] == [7]


@pytest.mark.parametrize(
    "settings", [{"shorts.count": 0}, {"shorts.enabled": False}, {"shorts.count": 0, "shorts.enabled": False}]
)
def test_off_makes_no_shorts_and_keeps_the_choices(ctx_factory, settings):
    from rushes.shorts_view import overview

    ctx = ctx_factory(**{"shorts.count": 1, **settings})
    _choose(ctx, (0, 1))
    ctx.o("short_1.mp4").write_bytes(b"earlier")
    assert _run_shorts(ctx) == []
    assert not ctx.o("short_1.mp4").exists()
    assert overview(ctx)["off"] and overview(ctx)["chosen"] == [{"from": 0, "to": 1}]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("chosen", [False, True])
def test_only_kept_words_reach_the_picker_and_the_upload(tmp_path, monkeypatch, capsys, chosen):
    from rushes.cli import main
    from rushes.stages import shorts

    ctx = _take_ctx(tmp_path, fit="crop")
    ctx.profile.values["shorts.min_s"] = 10
    if chosen:
        _choose(ctx, (0, 3))
    words = read_artifact(ctx.w("words.json"), "words")
    cut = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("words_out.json"), "words_out", [[1, 2, "Deleted sentence."]])
    offered, sent = [], []

    def pick(cfg, rows):
        offered.extend(row["text"] for row in rows)
        return rows

    def upload(meta, *args):
        sent.append(meta["snippet"])
        return {"video_id": "v", "read_back": "private", "requested": "private"}

    clip = ctx.o("short_1.mp4")

    def made(ctx, k, *_):
        shorts._new(ctx, k).write_bytes(b"clip")
        return {"file": str(clip)}

    ctx.profile.values["llm.routing"] = "local"  # the model picker only sees candidates when routing is on
    monkeypatch.setattr(shorts.roles, "pick", pick)
    monkeypatch.setattr(shorts, "short_audio", lambda *_: {"target": -14, "gain_db": 0, "lufs": -14, "true_peak": -1})
    monkeypatch.setattr(shorts, "render_fit", made)
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda *_, **__: None)
    monkeypatch.setattr("rushes.publish.youtube.upload", upload)
    ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": "Long video"}, "status": {}}))
    args = [
        "publish",
        str(ctx.take),
        "--out",
        str(ctx.outdir),
        "--short",
        "1",
        "--set",
        "publish.synthetic_media=false",
        "--json",
    ]
    for i in range(len(words)):
        source = [dict(w) for w in words]
        if source[i]["w"].endswith("."):
            source[i - 1]["w"] += "."
        write_artifact(ctx.w("words.json"), "words", source)
        write_artifact(ctx.w("edl.json"), "edl", cut | {"trimmed_words": [i]})
        expected = " ".join(w["w"] for k, w in enumerate(source) if k != i)
        offered.clear()
        [item] = _run_shorts(ctx)
        assert item["text"] == expected and item["title"] == expected.partition(".")[0]
        assert not offered if chosen else offered == [expected]
        capsys.readouterr()
        assert main([*args, "--dry-run"]) == 0
        preview = json.loads(capsys.readouterr().out)["data"]["body"]["snippet"]
        assert main(args) == 0
        assert preview == sent.pop() == {"title": item["title"], "description": expected}


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_publish_refuses_a_different_cut_even_if_the_short_says_the_same_words(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    ctx = _take_ctx(tmp_path, fit="crop")
    _choose(ctx, (0, 0))
    [item] = _run_shorts(ctx)
    assert item["text"] == "I built a small robot."
    ctx.o("meta.json").write_text(json.dumps({"snippet": {}, "status": {}}))
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda *_, **__: None)
    monkeypatch.setattr("rushes.publish.youtube.upload", lambda *_: pytest.fail("unexpected upload"))
    args = [
        "publish",
        str(ctx.take),
        "--out",
        str(ctx.outdir),
        "--short",
        "1",
        "--json",
        "--set",
        "publish.synthetic_media=false",
    ]
    cut = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", cut | {"trimmed_words": [12]})
    capsys.readouterr()
    for flags in (["--dry-run"], []):
        assert main([*args, *flags]) == 2
        assert "Short" in json.loads(capsys.readouterr().out)["error"]["message"]


@pytest.mark.parametrize("word", [".NET", ".5", ".gitignore", "3.14", "node.js", "example.org"])
def test_title_keeps_dots_in_words(word):
    assert shorts_choice.title_of(f"{word} works. More here.") == f"{word} works"
    assert shorts_choice.title_of(f"Try {word} now. More here.") == f"Try {word} now"


def test_a_title_falls_back_to_the_first_words():
    text = "... Here we go " + "again " * 20
    assert shorts_choice.title_of(text) == text[:90].rstrip()
    assert shorts_choice.title_of("...") == "..."


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_leading_dot_does_not_stop_the_stage(tmp_path):
    ctx = _take_ctx(tmp_path, fit="crop")
    _choose(ctx, (0, 0))
    words = read_artifact(ctx.w("words.json"), "words")
    for word, text in zip(words, ".NET makes this run faster.".split()):
        word["w"] = text
    write_artifact(ctx.w("words.json"), "words", words)
    ctx.w("words_out.json").unlink()
    [item] = _run_shorts(ctx)
    assert item["title"] == ".NET makes this run faster"


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_no_words_in_a_choice_leaves_existing_clips_alone(tmp_path):
    from rushes.pipeline import StageFailed

    ctx = _take_ctx(tmp_path, fit="crop")
    _choose(ctx, (0, 0), (1, 1))
    write_artifact(ctx.w("words.json"), "words", [{"t0": 0.6, "t1": 1, "w": "First."}, {"t0": 7, "t1": 8, "w": "Third."}])
    clip = ctx.o("short_1.mp4")
    clip.write_bytes(b"earlier")
    with pytest.raises(StageFailed, match="words"):
        _run_shorts(ctx)
    assert clip.read_bytes() == b"earlier" and not ctx.o("short_2.mp4").exists()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize(
    "bad", [[], [{"t0": 0, "t1": 1}], [{"t0": 0, "t1": 1, "w": None}], [{"t0": 2, "t1": 1, "w": "Backwards."}]]
)
def test_unreadable_words_leave_earlier_clips_alone(tmp_path, bad):
    from rushes.pipeline import StageFailed

    ctx = _take_ctx(tmp_path, fit="crop")
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": bad}))
    clip = ctx.o("short_1.mp4")
    clip.write_bytes(b"earlier")
    with pytest.raises(StageFailed, match="words"):
        _run_shorts(ctx)
    assert clip.read_bytes() == b"earlier"


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ('She said, "This one works well." Today I want to show you more.', 'She said, "This one works well"'),
        ("He asked “does it run?” Then it ran.", "He asked “does it run”"),
        ("It works (mostly.) Now the rest.", "It works (mostly)"),
        ("It works. “Now” the rest.", "It works"),
    ],
)
def test_a_title_ends_with_its_sentence_inside_quotation_marks(text, title):
    assert shorts_choice.title_of(text) == title


def test_shorts_say_the_words_of_the_captions_only_when_they_belong_to_this_cut(tmp_path):
    from rushes.util import cut_mark

    ctx = _take_ctx(tmp_path, fit="crop")
    cut = read_artifact(ctx.w("edl.json"), "edl")
    own = shorts_choice.edited_words(ctx.w("edl.json").parent, cut)
    corrected = [[a, b, "YouTube" if k == 0 else w] for k, (a, b, w) in enumerate(own)]
    write_artifact(ctx.w("words_out.json"), "words_out", {"words": corrected, "cut_hash": cut_mark(cut)})
    assert shorts_choice.edited_words(ctx.w("edl.json").parent, cut) == corrected
    assert shorts_choice.edited_words(ctx.w("edl.json").parent, cut | {"trimmed_words": [1]})[0][2] == own[0][2]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("said", [{"cut_hash": "an older cut"}, {}], ids=["older cut", "older Rushes"])
def test_the_sound_of_another_cut_makes_no_short(tmp_path, said):
    from rushes.pipeline import StageFailed
    from rushes.util import cut_mark

    ctx = _take_ctx(tmp_path, fit="crop")
    _choose(ctx, (0, 0))
    report = {"steps": [], "out": {}, "gates": {}, "pass": True}
    write_artifact(ctx.w("audio.json"), "audio", report | {"cut_hash": cut_mark(read_artifact(ctx.w("edl.json"), "edl"))})
    assert len(_run_shorts(ctx)) == 1
    before = ctx.o("short_1.mp4").read_bytes()
    write_artifact(ctx.w("audio.json"), "audio", report | said)
    with pytest.raises(StageFailed, match="older cut"):
        _run_shorts(ctx)
    assert ctx.o("short_1.mp4").read_bytes() == before


def test_the_mark_of_a_cut_does_not_depend_on_the_folder():
    from rushes.util import cut_mark

    cut = {"source": "/videos/take/take.mp4", "pieces": [{"src0": 0.0}]}
    assert cut_mark(cut) == cut_mark(cut | {"source": r"D:\moved\take\take.mp4"})
    assert len({cut_mark(cut), cut_mark(cut | {"pieces": []}), cut_mark(cut | {"source": "/videos/take/b.mp4"})}) == 3
