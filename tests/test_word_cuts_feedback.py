"""Taking a word out from Review or by asking for it: the ``words`` of a feedback change (#1061), and new caption words
asked for in plain text (#1025)."""

import json

import pytest

from rushes import directions as D
from rushes import feedback as fb
from rushes import review_pack
from rushes.artifacts import _check, write_artifact
from rushes.stages.cut import build_edl

from .test_storyboard_bind import cut_of
from .test_trims import make_ctx


def packed(ctx):
    return review_pack.build(ctx.outdir, take=ctx.take)


def piece_with(pack, text, out=None):
    """The kept piece and its word that reads ``text``."""
    return next((c, w) for c in pack["cuts"] for w in c.get("words") or [] if w["text"] == text and w.get("out") == out)


def change(pack, text, way="out", out=None):
    c, w = piece_with(pack, text, out)
    return {"id": c["id"], "rev": c["rev"], "action": "change", "words": {way: [w["ref"]]}}


def applied(ctx, *decisions, edits=None):
    doc = {"schema": "rushes.feedback/1", "decisions": list(decisions)}
    _check("feedback", doc, "feedback.json")
    got = fb.apply(packed(ctx), doc, edits or {})
    assert not got["for_agent"]["unmapped"] and not got["conflicts"]
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **got["edits"]}))
    return got


def playing(ctx):
    build_edl(ctx)
    return " ".join(w["text"] for c in packed(ctx)["cuts"] for w in c["words"] if not w.get("out"))


@pytest.fixture
def ctx(tmp_path):
    return cut_of(tmp_path, [{"line": 0}, {"line": 2}])[0]


def test_the_pack_lists_the_words_of_a_piece(ctx):
    pack = packed(ctx)
    write_artifact(
        ctx.w("review_pack.json"), "review_pack", {k: v for k, v in pack.items() if k not in ("schema", "path", "summary")}
    )  # checks it
    assert [w["text"] for c in pack["cuts"] for w in c["words"]] == "Hello there everyone. We um measured it twice.".split()
    assert not any(w.get("out") for c in pack["cuts"] for w in c["words"])


def test_a_word_goes_out_and_comes_back(ctx):
    got = applied(ctx, change(packed(ctx), "um"))
    assert set(got["edits"]) == {"cut_words"} and fb.rerun_from(got["changes"]) == "cut"
    assert playing(ctx) == "Hello there everyone. We measured it twice."
    _c, um = piece_with(packed(ctx), "um", "hand")
    assert um["entry"] == um["ref"], "it stays in the list, out by hand"
    got = applied(ctx, change(packed(ctx), "um", "back", "hand"), edits=got["edits"])
    assert got["edits"] == {} and "um" in playing(ctx)


def test_putting_back_a_word_the_storyboard_left_out_brings_only_that_word(tmp_path):
    from .test_storyboard_bind import script

    spec, at = script()
    ctx = cut_of(tmp_path, [{"line": 0}, {"span": (spec[10][1], at[2][1])}])[0]  # "measured it twice."
    assert playing(ctx).endswith("measured it twice.") and "We" not in playing(ctx)
    pack = packed(ctx)
    assert piece_with(pack, "We", "left")
    applied(ctx, change(pack, "We", "back", "left"))
    said = playing(ctx)
    assert "We measured it twice." in said and "um" not in said


def test_putting_back_a_word_the_cut_took_out_keeps_that_trim_away(tmp_path):
    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    assert "uh," not in playing(ctx)
    got = applied(ctx, change(packed(ctx), "uh,", "back", "trim"))
    assert got["edits"]["keep_trims"] == ["trim:main:1850-1900"]
    assert "uh," in playing(ctx)
    got = applied(ctx, change(packed(ctx), "uh,"), edits=got["edits"])
    assert "keep_trims" not in got["edits"] and got["edits"]["cut_words"] and "uh," not in playing(ctx)


def test_a_sentence_without_its_words_comes_back_as_a_whole(ctx):
    pack = packed(ctx)
    c = pack["cuts"][0]
    first = {"id": c["id"], "rev": c["rev"], "action": "change", "words": {"out": [w["ref"] for w in c["words"][:3]]}}
    got = applied(ctx, first)
    assert playing(ctx) == "We um measured it twice."
    (gone,) = [r for r in packed(ctx)["removed"] if r["text"].startswith("Hello")]
    got = applied(ctx, {"id": gone["id"], "rev": gone["rev"], "action": "reject"}, edits=got["edits"])
    assert not got["edits"].get("cut_words") and playing(ctx).startswith("Hello there everyone.")


def test_what_cannot_be_is_refused(ctx):
    pack = packed(ctx)
    good = change(pack, "um")
    index = fb._index(pack)
    ref = good["words"]["out"][0]
    assert fb.check_entry(good, index) == []
    assert "no such word" in fb.check_entry({**good, "words": {"out": ["word:main:1-2"]}}, index)[0]
    assert "at once" in fb.check_entry({**good, "words": {"out": [ref], "back": [ref]}}, index)[0]
    assert "neither" in fb.check_entry({**good, "words": {}}, index)[0]


# ----------------------------------------------------------------------------------------------------- in plain words
def out_time(pack, text, out=None):
    c, w = piece_with(pack, text, out)
    return c["out0"] + w["src0"] - c["src0"]


@pytest.mark.parametrize(
    "ask", ["take out the um at {t}", "Remove the word “um”", "cut “um” at {t}", 'please take "um" out', "drop the word um"]
)
def test_a_word_asked_out_in_plain_text(ctx, ask):
    pack = packed(ctx)
    t = out_time(pack, "um")
    got = D.parse(ask.format(t=f"{int(t // 60)}:{int(t % 60):02d}"), pack)
    assert got["understood"], got["message"]
    (row,) = got["changes"]
    assert row["decision"] == change(pack, "um") and row["stage"] == "cut" and row["say"].startswith("Take out “um” at 0:0")
    assert "um" in D.describe(row["decision"], pack)
    done = applied(ctx, row["decision"])
    assert "um" not in playing(ctx)
    pack = packed(ctx)
    back = D.parse("put the word um back", pack)
    assert back["understood"], back["message"]
    applied(ctx, back["changes"][0]["decision"], edits=done["edits"])
    assert "um" in playing(ctx)


def test_the_word_at_the_playhead_and_one_that_is_not_there(ctx):
    pack = packed(ctx)
    got = D.parse("take out the um", pack, at=out_time(pack, "um"))
    assert got["understood"] and got["changes"][0]["decision"] == change(pack, "um")
    miss = D.parse("take out the word banana", pack)
    assert not miss["understood"] and "no “banana” is said" in miss["message"]
    far = D.parse("take out the um at 9:59", pack)
    assert not far["understood"] and "near 9:59" in far["message"]


def test_what_is_left_of_a_doubled_word_is_the_one_that_is_meant(ctx):
    pack = packed(ctx)
    c, um = piece_with(pack, "um")
    rest = {**um, "ref": "word:main:1-2", "out": "left", "sid": 2, "rest": True}
    c["words"].insert(c["words"].index(um), rest)  # "um um", and the cut left the first one out
    got = D.parse("take out the word um", pack)
    assert got["changes"][0]["decision"]["words"] == {"out": ["word:main:1-2"]}
    um["text"] = "more"  # alone: a part of it can still be heard
    assert D.parse("take out the word um", pack)["changes"][0]["decision"]["words"] == {"out": ["word:main:1-2"]}
    del rest["rest"]
    assert not D.parse("take out the word um", pack)["understood"]


def test_a_caption_is_corrected_in_plain_text(ctx):
    pack = packed(ctx)
    pack["captions"] = [
        {"id": f"caption:000000000{k}", "rev": "00000000", "t0": k, "t1": k + 0.9, "src": k, "text": t}
        for k, t in enumerate(["Hello their everyone", "We measured it"])
    ]
    got = D.parse("Change the caption “Hello their everyone” to “Hello there everyone”.", pack)
    assert got["understood"] and got["changes"][0]["decision"]["text"] == "Hello there everyone"
    assert got["changes"][0]["decision"]["id"] == "caption:0000000000"
    got = D.parse('change this caption to "We measured it twice"', pack, selected="caption:0000000001")
    assert got["changes"][0]["decision"] | {"rev": ""} == {
        "id": "caption:0000000001", "rev": "", "action": "change", "text": "We measured it twice"}  # fmt: skip
    assert "no caption reads" in D.parse("change the caption “Nope” to “Yes”", pack)["message"]


def test_remove_fillers_keeps_the_sentence_through_the_next_cut(tmp_path, capsys):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    from .test_feedback import _cli

    ctx = make_ctx(tmp_path)
    assert playing(ctx) == "So the way uh, we keep track of it."
    args = [str(ctx.take), "--out", str(ctx.outdir), "-p", "vlog", "--text", "Remove filler words.", "--at", "0.6"]
    rc, env = _cli(capsys, "thread", "say", *args)
    assert rc == 0, env
    edits = read_artifact(ctx.take / "edits.json", "edits")
    assert not edits.get("cut") and not edits.get("cut_words"), edits
    assert edits["profile"] == {"cut.fillers": "remove"}
    assert "filler" in env["data"]["reply"]["text"].lower()
    again = Ctx(ctx.take, ctx.outdir, load("vlog"))
    assert playing(again) == "So the way we keep track of it."


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("Take out the background", "background"),
        ("Take the noise out", "noise"),
        ("Remove the background at 0:01", "background"),
        ("Please remove the uh", "uh"),
        ("remove the uh", "uh"),
    ],
)
def test_single_spoken_word_keeps_the_original_target(ctx, monkeypatch, text, word):
    pack = packed(ctx)
    words = [w for c in pack["cuts"] for w in c["words"]]
    for w, said in zip(words, "Check the background noise uh please.".split(), strict=False):
        w["text"] = said
    monkeypatch.setattr(review_pack, "build", lambda *a, **kw: pack)
    got = D.parse_to_run(ctx, ctx.profile, text, at=0.6)
    assert got["changes"][0]["decision"]["words"] == {"out": [piece_with(pack, word)[1]["ref"]]}
