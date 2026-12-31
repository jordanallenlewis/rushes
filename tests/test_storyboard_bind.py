"""The approved storyboard on the full words, and the cut that follows it (#849)."""

import random

import pytest

from rushes import pauses, review_pack
from rushes import trims as trimlib
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import cache_key, load_stages
from rushes.stages.captions import caption_stream
from rushes.stages.cut import build_edl
from rushes.storyboard import approve, bind, check, edits, pins
from rushes.storyboard.board import _played
from rushes.storyboard.follow_cut import PLANNED
from rushes.timeline import from_dicts, words_in_pieces

from .conftest import became
from .test_edges import _cut_ctx
from .test_storyboard_approve import approve_cli, board, ctx_of, go, started  # noqa: F401 - a fixture

SAID = [
    "Hello there everyone.",
    "Here is the second point.",
    "We um measured it twice.",
    "And then it worked.",
    "Thank you for watching.",
]


def script(lines=SAID, start=1.0, word=0.3, gap=0.1, pause=1.0):
    """``[(word, t0, t1)]`` of the lines and the time each line starts and ends."""
    out, at, t = [], [], start
    for line in lines:
        a = t
        for w in line.split():
            out.append((w, round(t, 3), round(t + word, 3)))
            t += word + gap
        at.append((a, round(t - gap, 3)))
        t += pause
    return out, at


def part(n, t0, t1, *, file="take.mp4", trims=(), again=False, words=None, **more):
    row = {
        "id": f"beat:{n:010x}",
        "n": n,
        "title": f"Part {n}",
        "file": file,
        "t0": t0,
        "t1": t1,
        "trims": [list(t) for t in trims],
    }
    row |= {"rank": float(n), "again": again, "seen": {"kind": "speaker"}, "cards": [], "camera": None, "next": "cut"}
    row |= {"join": "cut", "text": "", "words": [], "seconds": t1 - t0, "rev": f"r{n}", "approved": {"at": "now", "by": "person"}}
    return row | more


def approved(parts, heard, chapters=(), file="take.mp4"):
    doc = {
        "at": "now",
        "by": "person",
        "profile": "talking-head",
        "proposal": "0" * 16,
        "title": "A film",
        "music": None,
        "spelling": [],
    }
    return doc | {"parts": parts, "chapters": list(chapters), "heard": {file: [list(w) for w in heard]}, "unsupported": []}


def full(spec, move=lambda t: t):
    return [{"i": i, "w": w, "t0": move(a), "t1": move(b)} for i, (w, a, b) in enumerate(spec)]


ING = {"main": "/x/take.mp4", "duration": 40.0, "offsets": {}}


def text(rows, words, k):
    return " ".join(words[i]["w"] for i in rows[k]["words"])


@pytest.mark.parametrize("seed", range(6))
def test_words_are_found_when_their_times_move(seed):
    spec, at = script()
    rnd = random.Random(seed)
    base = rnd.uniform(-0.3, 0.3)
    words = [{"i": i, "w": w, "t0": max(0, a + (d := base if seed % 2 else rnd.uniform(-0.3, 0.3))), "t1": b + d}
             for i, (w, a, b) in enumerate(spec)]  # fmt: skip
    um = spec[9]
    assert um[0] == "um"
    doc = approved([part(1, *at[1]), part(2, *at[2], trims=[(um[1] - 0.05, um[2] + 0.05)]), part(3, *at[0])], spec)
    rows = bind.fit(doc, words, ING)
    assert [text(rows, words, k) for k in range(3)] == [SAID[1], "We measured it twice.", SAID[0]]
    assert not any(r["why"] for r in rows)


def test_a_word_only_the_full_read_heard_goes_with_its_neighbours():
    spec, at = script()
    more = sorted(
        [*spec, ("really", at[1][0] + 0.71, at[1][0] + 0.79), ("so", at[2][0] - 0.12, at[2][0] - 0.02)], key=lambda w: w[1]
    )
    words = full(more)
    rows = bind.fit(approved([part(1, *at[1]), part(2, *at[2])], spec), words, ING)
    assert text(rows, words, 0) == "Here is really the second point." and text(rows, words, 1).startswith("so We um")
    assert {words[i]["w"] for r in rows for i in r["words"] if i not in r["sure"]} == {"really", "so"}


def test_a_part_the_full_words_do_not_support_is_named():
    spec, at = script()
    other = [
        ("Nobody", *spec[3][1:]),
        ("bought", *spec[4][1:]),
        ("a", *spec[5][1:]),
        ("yellow", *spec[6][1:]),
        ("lamp.", *spec[7][1:]),
    ]
    words = full([*spec[:3], *other, *spec[8:]])
    p = [part(1, *at[0]), part(2, *at[1], text=SAID[1])]
    rows = bind.fit(approved(p, spec), words, ING)
    assert [bool(r["why"]) for r in rows] == [False, True]
    assert rows[1]["why"] == f'the full transcript hears "Nobody bought a yellow lamp." there, not "{SAID[1]}"'
    assert text(rows, words, 1) == "Nobody bought a yellow lamp."  # approved again as it is, that is what plays
    silent = bind.fit(approved(p, spec), full([*spec[:3], *spec[8:]]), ING)
    assert "hears no words there" in silent[1]["why"] and silent[1]["spans"]
    elsewhere = bind.fit(approved([part(1, 0, 2, file="street.mp4")], []), words, ING)
    assert "street.mp4 is not one of the recordings" in elsewhere[0]["why"] and not elsewhere[0]["spans"]


def test_a_word_spelled_differently_is_the_same_word():
    spec, at = script(["We asked Katherine about colour."])
    words = full([(w.replace("Katherine", "Kathryn").replace("colour", "color"), a, b) for w, a, b in spec])
    rows = bind.fit(approved([part(1, *at[0])], spec), words, ING)
    assert len(rows[0]["words"]) == 5 and not rows[0]["why"]


def test_several_recordings_joined_and_a_second_camera():
    spec, at = script(SAID[:1])
    words = full(spec, lambda t: t + 12.0)
    ing = ING | {"clips": [{"file": "one.mp4", "t0": 0.0, "t1": 12.0}, {"file": "two.mp4", "t0": 12.0, "t1": 30.0}]}
    rows = bind.fit(approved([part(1, *at[0], file="two.mp4")], spec, file="two.mp4"), words, ing)
    assert text(rows, words, 0) == SAID[0] and rows[0]["spans"] == [[at[0][0] + 12.0, at[0][1] + 12.0]]
    ing = ING | {"cam": "/x/face.mp4", "offsets": {"cam": 2.0}}
    words = full(spec, lambda t: t - 0.5)
    rows = bind.fit(
        approved([part(1, *at[0], file="face.mp4")], [(w, a + 1.5, b + 1.5) for w, a, b in spec], file="face.mp4"), words, ing
    )
    assert rows[0]["spans"][0][0] == pytest.approx(0.0)


# ------------------------------------------------------------------------------------------------------------- the cut
def cut_of(tmp_path, parts, *, chapters=(), edits=None, duration=None, prohibit=None, lines=SAID, cutting="", **values):
    spec, at = script(lines)
    ctx = _cut_ctx(tmp_path, spec, at, duration or at[-1][1] + 1.0, edits=edits)
    ctx.profile.values.update(values)
    got = [part(k + 1, *(at[p["line"]] if "line" in p else p["span"]), **{a: b for a, b in p.items() if a not in ("line", "span")})
           for k, p in enumerate(parts)]  # fmt: skip
    doc = ctx.approved = approved(got, spec, chapters) | ({"cutting": cutting} if cutting else {})
    words = read_artifact(ctx.w("words.json"), "words")
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
    edl = build_edl(ctx, prohibit=prohibit)
    return ctx, edl, heard(edl, words)


def heard(edl, words):
    """The words of the edit in playing order, read from its pieces."""
    out = []
    for p in edl["pieces"]:
        out += [w["w"] for w in words if p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"]]
    return " ".join(out)


def rows_of(ctx, step="cut"):
    return read_artifact(ctx.work / "followed" / f"{step}.json", "followed")["rows"]


def test_the_cut_plays_the_approved_words_in_the_approved_order(tmp_path):
    ctx, edl, said = cut_of(tmp_path, [{"line": 3}, {"line": 0}, {"line": 2}])
    assert said == f"{SAID[3]} {SAID[0]} {SAID[2]}"
    words = read_artifact(ctx.w("words.json"), "words")
    assert " ".join(w[2] for w in caption_stream(words, edl, [])[0]) == said, "the captions write what is said"
    assert [became(r) for r in rows_of(ctx)] == ["followed"] * 3
    assert edl["kept_sentences"] == [0, 2, 3] and edl["cut_sentences"] == [1, 4]


def test_the_cut_knows_what_the_approved_storyboard_showed_without_words(tmp_path, monkeypatch):
    """Speech nobody understood that was shown was left out knowingly; the approval keeps it and the cut asks for it."""
    from rushes.stages import cut
    from rushes.storyboard import approve
    from tests.test_storyboard_board import _laid, spoken

    look = spoken(["We measured it in the morning", "and the numbers were right."])
    look["files"][0] |= {"unclear": [[30.0, 36.5]], "duration": 40.0}
    doc = _laid(look)[1]
    name = look["files"][0]["name"]
    frozen = approve._frozen((doc, "0" * 16, {}, {}, {}), None, "talking-head", "person")
    assert frozen["without_words"] == {name: [[30.0, 36.5]]}

    ctx, _, _ = cut_of(tmp_path, [{"line": 0}, {"line": 3}])
    gap = {"t0": 30.0, "t1": 36.5, "speech_s": 6.0}
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "faster-whisper", "speech_gaps": [gap]})
    asked = []
    monkeypatch.setattr(cut, "check_missing_speech", lambda gaps, pieces, words, seen=(): asked.append((gaps, list(seen))))
    write_artifact(
        pins.run_folder(ctx) / pins.FILE, "storyboard_approved", ctx.approved | {"without_words": {"take.mp4": [[30.0, 36.5]]}}
    )
    build_edl(ctx)
    write_artifact(pins.run_folder(ctx) / pins.FILE, "storyboard_approved", ctx.approved | {"by": "profile"})
    build_edl(ctx)
    assert asked == [([gap], [(30.0, 36.5)]), ([gap], [])]


def test_part_of_a_sentence_and_a_word_taken_out(tmp_path):
    spec, at = script()
    half = (spec[4][1], at[1][1])  # "is the second point."
    um = spec[9]
    ctx, edl, said = cut_of(tmp_path, [{"span": half}, {"line": 2, "trims": [(um[1] - 0.02, um[2] + 0.02)]}])
    assert said == "is the second point. We measured it twice."
    left = {read_artifact(ctx.w("words.json"), "words")[i]["w"] for i in edl["trimmed_words"]}
    assert left == {"Here", "um"}
    assert all(became(r) == "followed" for r in rows_of(ctx))


def test_a_stumble_right_after_a_word_goes_with_its_cut():
    """The cut starts a little after the word that stays; a short "uh" in that air was taken out too."""
    said = [("There", 1.0, 1.14), ("are,", 1.22, 1.28), ("uh,", 1.32, 1.36), ("corals", 1.6, 2.16), ("there.", 2.3, 2.6)]
    words = full(said)
    kept, trims = _played([{"t0": a, "t1": b} for _, a, b in said], [0, 1, 3, 4], 0.35)
    assert trims == [pytest.approx([1.355, 1.525], abs=0.006)] and said[2][1] < trims[0][0]
    rows = bind.fit(approved([part(1, 1.0, 2.6, trims=trims)], said), words, ING)
    assert text(rows, words, 0) == "There are, corals there."
    cues = edits.captions_of({"beats": [{"id": "a", "heard": {"trims": trims}}], "left_out": []}, {"a": {"words": said}})
    assert " ".join(c[2] for c in cues["a"]) == "There are, corals there."


def test_a_stumble_the_quick_read_heard_as_part_of_a_word_is_not_approved():
    quick = [("to", 1.0, 1.2), ("mid-nineteenth", 1.4, 2.9), ("century.", 3.0, 3.4)]
    words = full([("to", 1.0, 1.2), ("mid,", 1.4, 1.55), ("uh,", 2.1, 2.2), ("nineteenth", 2.45, 2.9), ("century.", 3.0, 3.4)])
    row = bind.fit(approved([part(1, 1.0, 3.4)], quick), words, ING)[0]
    assert {words[i]["w"] for i in row["words"]} >= {"uh,"}  # it plays unless the style takes stumbles out
    assert "uh," not in {words[i]["w"] for i in row["sure"]}


def test_the_two_halves_of_one_sentence_can_change_places(tmp_path):
    spec, at = script()
    ctx, edl, said = cut_of(tmp_path, [{"span": (spec[5][1], at[1][1])}, {"span": (at[1][0], spec[4][2])}, {"line": 3}])
    assert said == f"the second point. Here is {SAID[3]}"


def test_the_profile_never_trims_an_approved_word(tmp_path):
    ctx, _, said = cut_of(tmp_path, [{"line": 2}, {"line": 3}], **{"cut.fillers": "remove"})
    assert said == f"{SAID[2]} {SAID[3]}"


BROKEN = ["Hello there everyone.", "It rose a lot a fi- It's the fifth of an ice age.", "And then it worked."]


WHOLE = ["Hello there everyone.", "I went in the scho- in the school that day.", "And then it worked."]


def _heard_again(tmp_path, shown, *, trims="keep", voice=True, keep=None, back=None, lines=BROKEN, **values):
    """The storyboard was made from quick words without the broken-off start (the words ``shown``); the full read hears it.
    ``keep``: the first and the last word a person keeps (edits.json ``keep_trims``); ``back``: a line that is not in the
    storyboard and that a person brought back."""
    spec, at = script(lines)
    quick = [w for k, w in enumerate(spec) if k not in shown]
    edits = {"keep_trims": [trimlib.anchor("main", spec[keep[0]][1], spec[keep[1]][2])]} if keep else None
    edits = {"keep": [back]} if back is not None else edits
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _, a, b in spec], at[-1][1] + 1.0, edits=edits)
    ctx.profile.values.update({"cut.false_starts": trims, "captions.clean_repeats": False} | values)
    # word times that are only a guess allow no clean cut
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "whisper.cpp", "timing": "aligned" if voice else "asr"})
    doc = ctx.approved = approved([part(k + 1, *a) for k, a in enumerate(at) if k != back], quick)
    words = read_artifact(ctx.w("words.json"), "words")
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
    edl = build_edl(ctx)
    found = read_artifact(ctx.w("trims.json"), "trims")["items"]
    captions = " ".join(w[2] for w in caption_stream(words, edl, found)[0])
    return " ".join(w[0] for w in quick), heard(edl, words), captions


@pytest.mark.parametrize("trims", ["keep", "remove"])
def test_a_broken_off_start_the_storyboard_does_not_show_is_not_heard(tmp_path, trims):
    """#997: the words in the video are the words of the storyboard, whatever the style does with false starts."""
    shown, said, captions = _heard_again(tmp_path, {7, 8}, trims=trims)
    assert "fi-" not in shown and said == captions == shown


@pytest.mark.parametrize("trims", ["keep", "remove"])
@pytest.mark.parametrize("clean", [True, False])
def test_a_broken_start_the_storyboard_shows_is_heard_and_written(tmp_path, trims, clean):
    shown, said, captions = _heard_again(tmp_path, set(), trims=trims, **{"captions.clean_repeats": clean})
    assert said == captions == shown == " ".join(BROKEN)


FILLED = ["Hello there everyone.", "We saw um a thing there.", "And then it worked."]
DOUBLED = ["Hello there everyone.", "I saw it a fi- a fifth time.", "And then it worked."]


@pytest.mark.parametrize(
    ("lines", "hidden", "gate", "ok"),
    [
        (BROKEN, set(), "edit_no_repeats", True),
        (BROKEN, {7, 8}, "edit_no_repeats", True),
        (DOUBLED, {7}, "edit_no_doubles", True),  # only "fi-" was not heard: the "a a" that is left was shown
        (FILLED, set(), "captions_no_fillers", True),
        (FILLED, None, "captions_no_fillers", False),
        (BROKEN, None, "edit_no_repeats", False),  # nobody approved it: still a fault
    ],
)
def test_the_final_check_lets_approved_words_pass(tmp_path, monkeypatch, lines, hidden, gate, ok):
    from pathlib import Path

    from rushes.stages import captions, cut, qa

    made = []
    monkeypatch.setitem(globals(), "build_edl", lambda ctx: made.append((ctx, cut.build_edl(ctx))) or made[0][1])
    _heard_again(tmp_path, hidden or set(), trims="remove", lines=lines)
    ctx, edl = made[0]
    if hidden is None:
        (ctx.work / "pins" / "cut.json").unlink()
    words = read_artifact(ctx.w("words.json"), "words")
    write_artifact(ctx.w("words_out.json"), "words_out", captions.output_words(words, edl["pieces"], captions.caption_skip(edl)))
    run = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.disfluency_family(run)
    assert run.gates[gate] is ok, run.info["disfluency"]


def test_what_the_storyboard_shows_of_a_broken_start_stays(tmp_path):
    """The quick read heard the "a": it is shown, so it plays; only the broken-off word goes."""
    shown, said, captions = _heard_again(tmp_path, {8})
    assert said == captions == shown and "a lot a It's" in said


@pytest.mark.parametrize("clean", [True, False])
@pytest.mark.parametrize("trims", ["keep", "remove"])
def test_a_broken_start_a_person_keeps_is_heard_and_written(tmp_path, trims, clean):
    """Whatever the style and the storyboard say: the later choice of a person stands, in the sound and in the captions."""
    _, said, captions = _heard_again(tmp_path, {7, 8}, trims=trims, keep=(7, 8), **{"captions.clean_repeats": clean})
    assert said == captions == " ".join(BROKEN)
    assert read_artifact(tmp_path / "run" / "work" / "trims.json", "trims").get("unmatched_vetoes", []) == []


@pytest.mark.parametrize("trims", ["keep", "remove"])
def test_a_broken_start_kept_before_the_storyboard_showed_a_part_of_it_stays(tmp_path, trims):
    """The entry names "a fi-"; the storyboard shows the "a" since, so only "fi-" is still in question."""
    _, said, captions = _heard_again(tmp_path, {8}, trims=trims, keep=(7, 8))
    assert said == captions == " ".join(BROKEN)


@pytest.mark.parametrize(("trims", "left"), [("keep", " ".join(BROKEN)), ("remove", " ".join(BROKEN).replace(" a fi-", ""))])
def test_a_sentence_a_person_brings_back_follows_the_style(tmp_path, trims, left):
    """The storyboard never held that sentence, so what it did not show there says nothing."""
    _, said, captions = _heard_again(tmp_path, set(), trims=trims, back=1)
    assert said == captions == left


@pytest.mark.parametrize("trims", ["keep", "remove"])
def test_a_piece_that_could_be_a_word_goes_only_where_the_storyboard_did_not_show_it(tmp_path, trims):
    for name, hidden in (("shown", set()), ("hidden", {5, 6, 7})):
        (folder := tmp_path / name).mkdir()
        shown, said, captions = _heard_again(folder, hidden, trims=trims, lines=WHOLE)
        assert said == captions == shown


def test_a_piece_the_storyboard_hides_is_in_no_caption_where_no_clean_cut_is_possible(tmp_path):
    shown, said, captions = _heard_again(tmp_path, {5, 6, 7}, voice=False, lines=WHOLE)
    assert "scho-" in said and captions == shown


STUTTER = ["Hello there everyone.", "Here the p- problem is hard.", "And then it worked."]


@pytest.mark.parametrize("trims", ["keep", "remove"])
@pytest.mark.parametrize(
    "line",
    [
        "Here the p- problem is hard.",
        "Here the e- economy is hard.",
        "We saw the scho- uh, the building.",
        "Here the pro- uh, plan failed.",
        "Here the vehi- car stopped.",
        "He saw Gre- Iceland today.",
    ],
)
def test_a_stutter_the_storyboard_does_not_show_is_neither_heard_nor_written(tmp_path, trims, line):
    """Also a known form ("e- economy"), and a piece before an "uh"."""
    k = len(STUTTER[0].split()) + line.split().index(next(w for w in line.split() if w.endswith("-")))
    lines, uh = [STUTTER[0], line, STUTTER[2]], "uh," in line
    shown, said, captions = _heard_again(tmp_path, {k, k + 1} if uh else {k}, trims=trims, lines=lines)
    assert captions == shown and "-" not in said
    assert said == shown or uh  # the "uh" follows cut.fillers of the style


def test_a_word_the_quick_read_wrote_as_one_is_shown():
    """The storyboard shows "t-test", the full words are "t-" and "test": both are approved."""
    for one, first, rest in (("t-test", "t-", "test"), ("D-Day", "D-", "Day"), ("user-friendly", "user-", "friendly")):
        said, at = script([f"We had a {first} {rest} there."])
        whole = [*said[:3], (one, said[3][1], said[4][2]), *said[5:]]
        rows = bind.fit(approved([part(1, *at[0])], whole), full(said), ING)
        assert rows[0]["sure"] == rows[0]["words"] == list(range(6))
        gone = [w for w in whole if w[0] != one] + [(rest, said[4][1], said[4][2])]  # it heard only the second half
        rows = bind.fit(approved([part(1, *at[0])], sorted(gone, key=lambda w: w[1])), full(said), ING)
        assert 3 not in rows[0]["sure"]


@pytest.mark.parametrize(
    ("quick", "words"),
    [
        ("t-tests", "t- test"),
        ("re-record", "re- recording"),
        ("re-re-record", "re- re- record"),
        ("co-founders", "co- uh, founder"),
        ("mum-in-law", "mum- in- law"),
        ("step-by-step", "step- by step"),
        ("gray-haired", "grey- haired"),
        ("Jean-Luc", "John- Luc"),
        ("rock-n-roll", "rock- 'n' roll"),
    ],
)
def test_a_word_written_as_one_is_shown_when_its_ending_differs(quick, words):
    said, at = script([f"We had a {words} there."])
    whole = [*said[:3], (quick, said[3][1], said[-2][2]), said[-1]]
    (row,) = bind.fit(approved([part(1, *at[0])], whole), full(said), ING)
    assert [w for k, (w, _, _) in enumerate(said) if k not in row["sure"] and w.endswith("-")] == []


def test_a_stutter_is_not_taken_for_a_word_written_as_one():
    said, at = script(["I c- can't do it."])
    (row,) = bind.fit(approved([part(1, *at[0])], [w for w in said if w[0] != "c-"]), full(said), ING)
    assert row["sure"] == [0, 2, 3, 4]
    for line in ("The clim- climate-change plan.", "The wel- well-known plan.", "The t- t-shirt plan."):
        said, at = script([line], word=0.15, gap=0.05)
        (row,) = bind.fit(approved([part(1, *at[0])], [w for w in said if not w[0].endswith("-")]), full(said), ING)
        assert row["sure"] == [0, 2, 3], line


def test_a_sentence_a_person_brings_back_keeps_a_piece_that_could_be_a_word(tmp_path):
    _, said, captions = _heard_again(tmp_path, set(), trims="remove", back=1, lines=WHOLE)
    assert said == captions == " ".join(WHOLE)


def test_a_word_kept_before_the_cut_took_the_words_in_front_of_it_stays(tmp_path):
    """An older entry names "fi-" alone."""
    _, said, captions = _heard_again(tmp_path, {7, 8}, trims="remove", keep=(8, 8))
    assert said == captions == " ".join(BROKEN)


def test_a_broken_word_is_in_no_caption_where_no_clean_cut_is_possible(tmp_path):
    shown, said, captions = _heard_again(tmp_path, {7, 8}, voice=False)
    assert "fi-" in said and captions == shown


def _warned(tmp_path):
    return [w for w in read_artifact(tmp_path / "run" / "work" / "edl.json", "edl")["warnings"] if "opposite" in w]


def test_a_negation_before_a_new_sentence_is_heard_and_written(tmp_path):
    lines = ["Hello there everyone.", "That is not- It is nothing new.", "And then it worked."]
    _, said, captions = _heard_again(tmp_path, {5}, trims="remove", lines=lines)
    assert said == captions == " ".join(lines) and _warned(tmp_path) == []


@pytest.mark.parametrize("trims", ["keep", "remove"])
@pytest.mark.parametrize(
    "negation", ["not-", "never-", "no-", "cannot-", "dont-", "hardly-", "ej-", "nul-", "nicht-", "pas-", "kein-"]
)
def test_a_negation_the_quick_read_missed_is_heard_and_written(tmp_path, negation, trims):
    """ "I do not- eat meat" never becomes "I do eat meat", whatever the storyboard shows."""
    lines = ["Hello there everyone.", f"I do {negation} eat meat.", "And then it worked."]
    _, said, captions = _heard_again(tmp_path, {5}, trims=trims, lines=lines)
    assert said == captions == " ".join(lines) and _warned(tmp_path) == []


@pytest.mark.parametrize(
    ("line", "at"),
    [("This is a ni- It's the ninth of them.", {5, 6}), ("Ich bin ni- nicht da.", {5}), ("Das ist nie- niemals gut.", {5})],
)
def test_half_a_word_that_looks_like_a_negation_goes(tmp_path, line, at):
    """ "ni" and "ne" are words of negation in some languages, and the start of "ninth" and "nicht" far more often."""
    shown, said, captions = _heard_again(tmp_path, at, lines=["Hello there everyone.", line, "And then it worked."])
    assert said == captions == shown and _warned(tmp_path) == []


def test_the_words_in_front_of_a_negation_that_is_heard_are_in_the_captions_too(tmp_path):
    lines = ["Hello there everyone.", "It is not- it is notable.", "And then it worked."]
    _, said, captions = _heard_again(tmp_path, {3, 4, 5}, voice=False, lines=lines)
    assert said == captions == " ".join(lines)


@pytest.mark.parametrize("line", ["That is not- nothing at all.", "I do not- uh, eat meat.", "It is not- notable at all."])
def test_a_style_that_keeps_false_starts_keeps_the_negation(tmp_path, line):
    """The storyboard is no reason to cut it: only a style that removes false starts does, and says so."""
    for trims, voice in (("keep", True), ("keep", False), ("remove", True)):
        (folder := tmp_path / f"{trims}{voice}").mkdir()
        lines = ["Hello there everyone.", line, "And then it worked."]
        _, said, captions = _heard_again(folder, {5}, trims=trims, voice=voice, lines=lines)
        if trims == "keep":
            assert said == captions == " ".join(lines) and _warned(folder) == []
        else:
            assert "not-" not in said and len(_warned(folder)) == 1


def test_a_negation_that_is_still_heard_is_in_the_captions(tmp_path):
    """No clean cut is possible: the captions say what the sound says. A stutter in front of the "not" is still left out."""
    for name, line, shown in (
        ("filler", "I do not- uh, eat meat.", "I do not- uh, eat meat."),
        ("stutter", "I do no- not eat meat.", "I do not eat meat."),
    ):
        (folder := tmp_path / name).mkdir()
        _, said, captions = _heard_again(folder, {5}, voice=False, lines=["Hello there everyone.", line, "And then it worked."])
        assert line in said and shown in captions and _warned(folder) == []


def test_the_opening_line_plays_again_in_its_place(tmp_path):
    ctx, edl, said = cut_of(tmp_path, [{"line": 3, "again": True}, {"line": 0}, {"line": 1}, {"line": 3}])
    assert said == f"{SAID[3]} {SAID[0]} {SAID[1]} {SAID[3]}"
    assert edl["cold_open"]["source"] == "storyboard" and edl["pieces"][0]["cold_open"]
    from rushes import cold_open

    words, sents = (read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "sentences"))
    assert cold_open.gate(edl, words, sents, 1 / 30) == (True, [])


def test_private_words_are_left_out_and_the_part_says_so(tmp_path):
    ctx, edl, said = cut_of(tmp_path, [{"line": 0}, {"line": 1}, {"line": 3}], prohibit={1})
    assert said == f"{SAID[0]} {SAID[3]}"
    row = rows_of(ctx)[1]
    assert became(row) == "not_possible" and "private" in row["why"]


def test_a_later_change_in_review_comes_before_the_storyboard(tmp_path):
    ctx, _, said = cut_of(tmp_path, [{"line": 0}, {"line": 1}, {"line": 3}], edits={"cut": [3], "keep": [2]})
    assert said == f"{SAID[0]} {SAID[1]} {SAID[2]}"
    rows = rows_of(ctx)
    assert [became(r) for r in rows] == ["followed", "adjusted", "adjusted"]
    assert all("changed by you in Review" in r["note"] for r in rows[1:])


def test_a_stretch_without_words_plays_in_its_place(tmp_path):
    lines = [*SAID[:3]]
    ctx, edl, said = cut_of(tmp_path, [{"line": 1}, {"span": (12.0, 14.5)}, {"line": 0}], lines=lines, duration=16.0)
    assert said == f"{SAID[1]} {SAID[0]}"
    silent = [p for p in edl["pieces"] if p["src0"] >= 11.9]
    assert len(silent) == 1 and silent[0]["src1"] - silent[0]["src0"] == pytest.approx(2.5, abs=0.07)
    assert edl["pieces"].index(silent[0]) not in (0, len(edl["pieces"]) - 1)
    assert all(became(r) == "followed" for r in rows_of(ctx))


@pytest.mark.parametrize("edits", [None, {"keep_spans": ["main:14500-15500"]}])
def test_an_approved_stretch_without_words_is_a_planned_pause(tmp_path, edits):
    """The final check of pauses lets an approved stretch, and what a person puts in after it, play; nothing beyond it."""
    parts = [{"line": 1}, {"span": (12.0, 14.5)}, {"line": 0}]
    ctx, edl, _ = cut_of(tmp_path, parts, lines=SAID[:3], duration=16.0, edits=edits)
    words = read_artifact(ctx.w("words.json"), "words")
    said = [[a, b, w] for a, b, w in words_in_pieces(words, from_dicts(edl["pieces"]))]
    (row,) = [r for r in edl["pauses"] if r["kind"] == "asked"]
    assert row["s"] > (3.4 if edits else 2.4) and not pauses.over(said, edl["pauses"], 1.2)
    late = [[a + 1.0, b + 1.0, w] if a > row["t0"] else [a, b, w] for a, b, w in said]  # a second nobody approved
    assert pauses.over(late, edl["pauses"], 1.2)
    one = [(12.0, 13.0)]
    assert pauses._shown(edl["pieces"], row["t0"], row["t1"], one * 2) == pytest.approx(1.0, abs=0.07), "counted once"


def test_a_recording_without_speech_follows_the_storyboard(tmp_path):
    ctx, edl, _ = cut_of(tmp_path, [{"span": (6.0, 8.0)}, {"span": (3.0, 5.0)}], lines=["mm"], duration=10.0)
    assert [(p["src0"], p["src1"]) for p in edl["pieces"]] == [(6.0, 8.0), (3.0, 5.0)]
    assert all(became(r) == "followed" for r in rows_of(ctx))


SILENT = [{"span": (6.0, 8.0)}, {"span": (3.0, 5.0)}]


def spans(edl):
    return [(round(p["src0"], 2), round(p["src1"], 2)) for p in edl["pieces"]]


@pytest.mark.parametrize(
    ("edits", "plays", "why"),
    [
        ({"cut_spans": ["main:6000-7000"]}, [(7.0, 8.0), (3.0, 5.0)], "1.0 s are left out"),
        ({"cut_spans": ["main:6000-8000"]}, [(3.0, 5.0)], "this part is left out"),
        ({"cut_spans": ["main:6500-7000"]}, [(6.0, 6.5), (7.0, 8.0), (3.0, 5.0)], "0.5 s are left out"),
        ({"keep_spans": ["main:8000-9000"]}, [(6.0, 9.0), (3.0, 5.0)], "1.0 s are put in"),
        ({"keep_spans": ["main:5500-6000"], "cut_spans": ["main:7000-8000"]}, [(5.5, 7.0), (3.0, 5.0)], "left out and 0.5 s are put in"),
    ],
)  # fmt: skip
def test_a_change_by_hand_wins_over_the_storyboard(tmp_path, edits, plays, why):
    say = lambda n, e: cut_of(tmp_path / n, SILENT, lines=["mm"], duration=10.0, edits=e)  # noqa: E731
    ctx, edl, _ = say("changed", {"schema": "rushes.edits/2"} | edits)
    assert spans(edl) == plays, "the other part and the order stay as approved"
    first, second = rows_of(ctx)
    assert became(first) == "adjusted" and first["note"].startswith("changed by you in Review: ") and why in first["note"]
    assert became(second) == "followed"
    _, back, _ = say("withdrawn", {"schema": "rushes.edits/2"})
    assert spans(back) == [(6.0, 8.0), (3.0, 5.0)] and all(p["reason"] == PLANNED for p in back["pieces"])


def test_the_final_check_accepts_what_the_person_changed(tmp_path):
    """``storyboard_match`` notes a change made in Review and does not stop the video, also when it has words in it; the
    same cut without the change in Review is a fault."""

    def judge(name, edits, forget=False):
        ctx, edl, _ = cut_of(tmp_path / name, SILENT, lines=["mm"], duration=10.0, edits={"schema": "rushes.edits/2"} | edits)
        words = read_artifact(ctx.w("words.json"), "words")
        docs = {
            "words": words,
            "edl": edl,
            "ingest": read_artifact(ctx.w("ingest.json"), "ingest"),
            "edits": {} if forget else edits,
        }
        return check.match(ctx.approved, docs, {"cut": rows_of(ctx)}, None, {}, skipped=set(check.OWNERS) - {"cut"}), edl

    res, _ = judge("as approved", {})
    assert not res["faults"] and res["as_approved"] == 2
    res, _ = judge("out", {"cut_spans": ["main:6000-8000"]})
    assert not res["faults"] and "Part 1: changed by you in Review: this part is left out." in res["text"]
    res, _ = judge("longer", {"keep_spans": ["main:8000-9000"]})
    assert not res["faults"] and res["as_approved"] == 1 and "1.0 s are put in" in res["text"], res["text"]
    res, edl = judge("with speech", {"keep_spans": ["main:500-2000"]})  # its one word is on no part of the storyboard
    assert not res["faults"] and spans(edl)[0] == (0.5, 2.0), res["text"]
    res, _ = judge("forgotten", {"cut_spans": ["main:6000-8000"]}, forget=True)
    assert res["faults"] == 1


def test_a_part_put_in_by_hand_plays_after_the_part_before_it(tmp_path):
    ctx, edl, _ = cut_of(tmp_path, SILENT, lines=["mm"], duration=12.0, edits={"schema": "rushes.edits/2", "keep_spans": ["main:9500-10500"]})  # fmt: skip
    assert spans(edl) == [(6.0, 8.0), (9.5, 10.5), (3.0, 5.0)]
    assert [became(r) for r in rows_of(ctx)] == ["adjusted", "followed"]


def test_a_change_by_hand_beside_spoken_parts(tmp_path):
    parts = [{"line": 1}, {"span": (12.0, 14.5)}, {"line": 0}]
    edits = {"schema": "rushes.edits/2", "cut_spans": ["main:12000-13000"]}
    ctx, edl, said = cut_of(tmp_path, parts, lines=[*SAID[:3]], duration=16.0, edits=edits)
    assert said == f"{SAID[1]} {SAID[0]}"
    assert [became(r) for r in rows_of(ctx)] == ["followed", "adjusted", "followed"]
    assert not any("cut_spans" in w for w in edl["warnings"])
    # speech goes by its sentences: a stretch over it changes no word and says so
    spec, at = script([*SAID[:3]])
    over = {"schema": "rushes.edits/2", "cut_spans": [f"main:{round(at[1][0] * 1000)}-{round(at[1][1] * 1000)}"]}
    _, edl, said = cut_of(tmp_path / "speech", parts, lines=[*SAID[:3]], duration=16.0, edits=over)
    assert said == f"{SAID[1]} {SAID[0]}" and any("leave that out by its sentence" in w for w in edl["warnings"])


def test_review_says_what_the_storyboard_left_out(tmp_path):
    ctx, edl, _ = cut_of(tmp_path, [{"line": 0}, {"line": 3}], edits={"schema": "rushes.edits/2", "cut": [3], "keep": [2]})
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    board = review_pack.board_reasons(ctx.work, sents)
    p = review_pack.pack(edl, sentences=sents, flags={"1": ["retake"], "2": ["retake"]}, edits_cut={3}, board=board)
    assert {r["sid"]: r["reasons"] for r in p["removed"]} == {1: ["storyboard"], 3: ["edits.json"], 4: ["storyboard"]}
    by = {s["sid"]: s.get("reasons") for c in p["cuts"] for s in c["sentences"]}
    assert by == {0: None, 2: ["storyboard"]}, "letting go of the keep is enough to leave it out again"


def test_chapters_are_where_the_storyboard_has_them(tmp_path):
    lines = [f"{s} And this goes on for quite a while with many more words here." for s in SAID]
    ids = [f"beat:{n:010x}" for n in (1, 2, 3)]
    chapters = [{"beat": i, "title": t} for i, t in zip(ids, ("Third", "First", "Second"))]
    ctx, edl, _ = cut_of(tmp_path, [{"line": 2}, {"line": 0}, {"line": 1}], lines=lines, chapters=chapters,
                         **{"plan.chapter_min_gap": 2})  # fmt: skip
    assert [c["title"] for c in edl["chapters"]] == ["Third", "First", "Second"], edl["warnings"]
    rows = [r for r in rows_of(ctx) if "/chapter:" in r["key"]]
    assert [(r["id"], became(r)) for r in rows] == [(i, "followed") for i in ids]
    write_artifact(ctx.w("plan.json"), "plan", {"chapters": edl["chapters"]})
    ctx.profile.values["plan.chapters"] = False
    assert not build_edl(ctx)["chapters"]
    assert "turned off" in rows_of(ctx)[-1]["note"], "said, and no reason to stop"
    ctx, edl, _ = cut_of(tmp_path / "short", [{"line": 0}, {"line": 1}], chapters=chapters[:2])
    lost = [(r["why"], r["note"]) for r in rows_of(ctx) if "/chapter:" in r["key"]]
    few = "is left out, because the chapters are too few, too close together or turned off"
    assert lost == [("", f'the chapter "{c["title"]}" {few}') for c in chapters[:2]]
    assert check.missing(ctx, "cut", ctx.approved) == []


@pytest.mark.parametrize("change", ["rename", "remove", "off"])
def test_review_replaces_only_the_chapters_it_names(tmp_path, change):
    lines = [f"{s.rstrip('.')} and a few more words make this one long enough for a chapter." for s in SAID]
    order = [2, 0, 1, 3]
    chapters = [{"beat": f"beat:{n:010x}", "title": f"Chapter {i}"} for n, i in enumerate(order, 1)]
    edited = [{"id": i, "title": c["title"]} for i, c in zip(order, chapters)]
    if change == "rename":
        edited[1]["title"] = "The new title"
    elif change == "remove":
        edited.pop(1)
    else:
        edited.clear()
    ctx, edl, _ = cut_of(
        tmp_path,
        [{"line": i} for i in order],
        lines=lines,
        chapters=chapters,
        edits={"chapters": edited},
        **{"plan.chapter_min_gap": 2, "plan.chapters": bool(edited)},
    )
    assert [c["title"] for c in edl["chapters"]] == [c["title"] for c in edited]
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "edl", "ingest", "sentences")}
    docs |= {"edits": ctx.edits()}
    assert not check.missing(ctx, "cut", ctx.approved)
    report = check.match(ctx.approved, docs, {"cut": rows_of(ctx)}, None, {})
    states = [report["states"][r["key"]] for r in rows_of(ctx) if "/chapter:" in r["key"]]
    wanted = {"rename": ["done"] * 4, "remove": ["done", "off", "done", "done"], "off": ["off"] * 4}
    assert not report["faults"] and states == wanted[change]
    docs["edl"]["chapters"] = edl["chapters"][:-1] if edited else [{"id": 2, "title": "Chapter 2", "t": 0}]
    report = check.match(ctx.approved, docs, {"cut": rows_of(ctx)}, None, {})
    assert not report["faults"] and {d["state"] for d in report["differences"]} == {"adjusted"}, "a chapter is noted"
    assert not edited or f'"{edited[-1]["title"]}" is left out' in report["differences"][-1]["why"]


# ------------------------------------------------------------------------------------------------------- the whole way
def test_pins_change_only_the_steps_they_are_for(sample_run):
    ctx = ctx_of(sample_run)
    was = {n: cache_key(ctx, st) for n, st in load_stages().items()}
    pins.write(ctx.work, {"cut": [{"key": "a/words", "id": "a"}]})
    now = {n: cache_key(ctx, st) for n, st in load_stages().items()}
    assert {n for n in was if was[n] != now[n]} == {"cut", "scan"}
    pins.write(ctx.work, {"captions": [{"key": "a/spelling0.0", "id": "a"}]})
    now = {n: cache_key(ctx, st) for n, st in load_stages().items()}
    assert {n for n in was if was[n] != now[n]} == {"captions", "spokentype", "matte"}
    pins.write(ctx.work, {})
    assert {n: cache_key(ctx, st) for n, st in load_stages().items()} == was and not (ctx.work / "pins").exists()


def test_an_approved_storyboard_is_cut_as_approved(sample_run, capsys):
    board(sample_run, capsys)
    assert approve_cli(sample_run) == 0
    capsys.readouterr()
    rc, doc = go(sample_run, capsys, "--only", "cut")
    assert rc == 0, doc
    ctx = ctx_of(sample_run)
    words = read_artifact(ctx.w("words.json"), "words")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    doc = approve.load(sample_run.out)
    want = " ".join(w[0] for p in doc["parts"] for w in p["words"])
    assert heard(edl, words) == want
    assert all(became(r) == "followed" for r in rows_of(ctx))


def test_a_part_the_recording_does_not_say_holds_the_run(sample_run, capsys, started):  # noqa: F811
    board(sample_run, capsys)
    assert approve_cli(sample_run) == 0
    doc = approve.load(sample_run.out)
    first = doc["parts"][1]
    for w in doc["heard"][first["file"]]:
        if first["t0"] <= w[1] <= first["t1"]:
            w[0] = "xyzzy"
    write_artifact(sample_run.out / approve.FILE, "storyboard_approved", doc)
    rc, out = go(sample_run, capsys)
    assert rc != 0 and not set(started) - set(approve.LIGHT)
    assert f'Part 2 ("{first["title"]}") does not fit the recording' in out["error"]["message"]
    assert not (sample_run.out / "work/pins").exists()
    assert approve_cli(sample_run) == 0  # looked at, and approved as it is
    doc = approve.load(sample_run.out)
    assert [u["accepted"] for u in doc["unsupported"]] == [True]


def test_an_automatic_run_says_yes_for_nobody(sample_run, capsys):
    """It goes on with a part the recording does not support, and a later run that asks still asks."""
    board(sample_run, capsys)
    assert approve_cli(sample_run) == 0
    doc = approve.load(sample_run.out)
    first = doc["parts"][1]
    for w in doc["heard"][first["file"]]:
        if first["t0"] <= w[1] <= first["t1"]:
            w[0] = "xyzzy"
    write_artifact(sample_run.out / approve.FILE, "storyboard_approved", doc)
    ctx = ctx_of(sample_run)
    gate = approve.Gate(ctx, "auto")
    assert gate._bind(ctx) is None
    doc = approve.load(sample_run.out)
    assert doc["by"] == "person" and [u["accepted"] for u in doc["unsupported"]] == [False]
    assert "does not fit the recording" in approve.Gate(ctx, "ask")._bind(ctx).message


def test_withdrawing_takes_the_pins_away(sample_run, capsys):
    board(sample_run, capsys)
    assert approve_cli(sample_run) == 0
    capsys.readouterr()
    assert go(sample_run, capsys, "--only", "cut", ask=None)[0] == 0
    assert (sample_run.out / "work/pins/cut.json").is_file()
    assert approve_cli(sample_run, "withdraw") == 0
    assert go(sample_run, capsys, "--only", "cut", ask="off")[0] == 0
    assert not (sample_run.out / "work/pins").exists() and not (sample_run.out / "work/followed/cut.json").exists()


def test_a_partial_privacy_drop_does_not_quote_the_part(tmp_path, capsys, monkeypatch):
    import io

    from rushes import events, pipeline, util

    monkeypatch.setattr(util, "QUIET", False)
    _, at = script()
    ctx, edl, _ = cut_of(tmp_path, [{"span": (at[0][0], at[1][1]), "title": "Hello"}], prohibit={0})
    assert edl["scan_dropped"] == [0]
    messages = check.missing(ctx, "cut", ctx.approved)
    assert len(messages) == 1 and "Part 1" in messages[0] and "private" in messages[0]
    rows = rows_of(ctx)
    assert "Hello" not in str([rows, messages])
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "edl", "ingest")}
    assert "Hello" not in str(check.match(ctx.approved, docs, {"cut": rows}, None, {}))
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", ctx.approved)
    ctx._shared["storyboard"] = approve.Gate(ctx, "ask")
    output = io.StringIO()
    ctx.events = events.Events(sinks=[output])
    ctx.events.start_run(ctx.outdir, ["scan"], take=str(ctx.take), profile="t")
    ctx.events.stage_start("scan", "privacy")
    assert not pipeline._storyboard_gate(ctx, "scan", after=True)
    for message in (output.getvalue(), str(pipeline.load_state(ctx)), capsys.readouterr().err):
        assert "Part 1" in message and "private" in message and "Hello" not in message


def test_only_a_fresh_scan_lifts_what_an_earlier_one_took_out(tmp_path):
    from .test_privacy_drops import _scan_cut

    ctx, original, _ = cut_of(tmp_path, [{"line": 0}, {"line": 1}])
    _scan_cut(ctx)
    assert build_edl(ctx)["scan_dropped"] == [1]
    ctx.profile.values["scan.words"] = []
    assert build_edl(ctx)["scan_dropped"] == [1] and check.missing(ctx, "cut", ctx.approved)
    _scan_cut(ctx, "nobody")
    assert read_artifact(ctx.w("edl.json"), "edl")["pieces"] == original["pieces"]
    assert not check.missing(ctx, "cut", ctx.approved)


@pytest.mark.parametrize("loss", ["everything", "other half", "five frames", "speech"])
def test_review_allows_only_the_interval_left_out(tmp_path, loss):
    _, at = script()
    if loss == "speech":
        parts = [{"span": (at[0][0], at[1][1])}, {"line": 2}]
        edits = {"cut": [0]}
    else:
        parts, edits = SILENT, {"cut_spans": ["main:6000-7000"]}
    ctx, edl, _ = cut_of(tmp_path, parts, edits=edits, lines=SAID if loss == "speech" else ["mm"], duration=16.0)
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("ingest", "words", "edl", "sentences")}
    docs["edits"] = ctx.edits()

    def faults():
        return check.match(ctx.approved, docs, {"cut": rows_of(ctx)}, None, {})["faults"]

    assert not faults() and not check.missing(ctx, "cut", ctx.approved)
    if loss == "speech":
        docs["edits"] = {"cut": [3]}
        assert faults()
        docs["edits"] = ctx.edits()
    if loss == "other half":
        edl["pieces"][0].update(src0=6.0, src1=7.0)
    elif loss == "five frames":
        edl["pieces"][0]["src0"] += 5 / edl["fps"]
    else:
        edl["pieces"].pop(0)
    docs["edl"] = edl
    write_artifact(ctx.w("edl.json"), "edl", edl)
    assert faults() and check.missing(ctx, "cut", ctx.approved)


def test_scan_can_restore_every_file_the_rebuilt_cut_writes():
    stages = load_stages()
    assert set(stages["cut"].footprint) <= set(stages["scan"].footprint)


def test_each_pin_read_by_a_step_is_declared_once(ctx_factory):
    from rushes.sched import matches

    ctx, stages = ctx_factory(), load_stages()
    pins.write(ctx.work, {step: [{"key": "a", "id": "a"}] for step in ("cut", "spokentype", "captions")})
    for name in ("cut", "scan", "spokentype", "captions", "matte"):
        step = stages[name]
        paths = [p for p in step.input_paths(ctx) if p.parent == ctx.work / "pins"]
        assert paths and len(paths) == len(set(paths))
        for path in paths:
            assert any(matches(p, path.relative_to(ctx.outdir).as_posix()) for p in step.need_list(ctx.profile)), step.name


@pytest.mark.parametrize("edits", [{"cold_open": "off"}, {"cold_open": 1}, {"cut": [0]}, {"cut_words": ["word:main:1000-1300"]}])
def test_review_changes_only_the_named_speech(tmp_path, edits):
    parts = [{"line": 3, "again": True}, {"line": 0}, {"line": 1}, {"line": 3}]
    ctx, _, _ = cut_of(tmp_path, parts, edits=edits)
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "edl", "ingest", "sentences", "trims")}
    docs["edits"] = edits
    assert not check.missing(ctx, "cut", ctx.approved)
    result = check.match(ctx.approved, docs, {"cut": rows_of(ctx)}, None, {})
    assert not result["faults"], result["text"]
    if edits.get("cold_open") == "off" or "cut" in edits:
        assert list(result["states"].values()).count("off") == 1


def test_who_took_out_the_last_chapter():
    """Taking out the last chapter turns chapters off for this video: a person's choice. Otherwise it is missing, and an
    empty list alone says nothing."""
    from rushes.storyboard import follow_cut

    ask = {"key": "p1/chapter", "id": "p1", "title": "Harbour"}
    part, words = {"id": "p1", "words": [0]}, [{"t0": 1.0, "t1": 1.4}]
    edl = {"pieces": [{"src0": 0.0, "src1": 9.0, "out0": 0.0}], "chapters": []}
    why = lambda edits, off=False: follow_cut.chapters([ask], [part], words, {0}, {0: 4}, edl, edits, off)["p1/chapter"]  # noqa: E731
    assert why({"chapters": []}, True) == follow_cut.HAND
    assert why({"chapters": [{"id": 9, "title": "Another"}]}) == follow_cut.HAND
    assert why({"chapters": []}) == why({}) not in ("", follow_cut.HAND)
