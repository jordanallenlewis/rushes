"""Nothing of a sentence with something private in it is written into a warning, a log line, an event or a review text.
The cut runs before the scan has looked, and also when the scan only reports or stops (``scan.on_hit``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import review, review_pack
from rushes.stages.cut import Quotes, build_edl

from .test_cold_open import build as open_build
from .test_cold_open import ctx_of as open_ctx
from .test_damage import cut_with_damage
from .test_edges import TAKE, VOICE, _cut_ctx

ALL = {"scan.enabled": True, "scan.words": ["."], "scan.secrets": False, "scan.pii": False}  # everything said is private


class Told:
    """What a build tells: its warnings, its log and its events."""

    def __init__(self, ctx, capsys, monkeypatch):
        self.ctx, self.capsys, self.events = ctx, capsys, []
        monkeypatch.setattr(type(ctx.events), "decided", lambda _s, *a, **k: self.events.append([a, k]))

    def text(self, edl) -> str:
        kept = self.ctx.w("decisions.json")
        rows = [d for d in json.loads(kept.read_text(encoding="utf-8"))["decisions"]] if kept.exists() else []
        out = self.capsys.readouterr()
        return "\n".join([*edl["warnings"], *edl["reject"], out.out, out.err, repr(self.events), repr(rows)])


def _quoted(ctx, told: str) -> list[str]:
    """The words and sentences of the transcript that stand in ``told`` in quotation marks."""
    words = [w["w"] for w in json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]]
    sents = [s["text"] for s in json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]]
    return [w for w in {*words, *(w.strip(".,?!") for w in words)} if f"'{w}'" in told or f"“{w}”" in told] + [
        s for s in sents if s in told or s[-12:] in told
    ]


RUN_ON = [*TAKE[:8], ("And", 8.0, 8.2), ("then", 8.3, 8.5), ("the", 8.6, 9.0)]
CASES = {
    # name: (spec, voice, duration, edits, what is told)
    "cut off at the end": (TAKE, VOICE, 9.02, None, "the recording cuts it off"),
    "cut off and kept": (TAKE, VOICE, 9.02, {"keep": [2]}, "although the recording cuts it off"),
    "already sounding": ([("Hello", 0.0, 0.4), *TAKE[1:]], [(0.0, 0.4), *VOICE], 12.0, None, "already sounds at the first frame"),
    "ends mid-sentence": (RUN_ON, VOICE, 14.0, None, "ending trimmed"),
    "a word past the end": ([*TAKE[:7], ("point.", 6.3, 7.4)], [(2.0, 3.6), (5.0, 7.0)], 7.0, {"keep": [1]}, "limited"),
    "a word taken out": (TAKE, VOICE, 12.0, {"cut_words": ["word:main:5600-5700"]}, "word taken out"),
}


@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
@pytest.mark.parametrize("case", list(CASES))
def test_a_warning_never_quotes_what_is_private(tmp_path, capsys, monkeypatch, case, private):
    spec, voice, duration, edits, what = CASES[case]
    ctx = _cut_ctx(tmp_path, spec, voice, duration, edits=edits)
    ctx.profile.values.update(ALL if private else {"scan.enabled": True, "scan.words": []})
    told = Told(ctx, capsys, monkeypatch)
    text = told.text(build_edl(ctx))
    assert what in text  # the message itself is there
    assert bool(_quoted(ctx, text)) is not private, text


def test_a_damaged_private_sentence_is_not_quoted(tmp_path, capsys):
    edl = cut_with_damage(tmp_path, [(165, 190)], **ALL)
    assert any("damaged" in w for w in edl["warnings"])
    text = "\n".join(edl["warnings"]) + "".join(capsys.readouterr())
    assert "second" not in text


def test_the_opening_line_is_not_told_when_it_is_private(tmp_path, capsys, monkeypatch):
    ctx = open_ctx(tmp_path, **ALL)
    told = Told(ctx, capsys, monkeypatch)
    edl, _, _ = open_build(ctx)
    text = told.text(edl)
    assert edl["cold_open"]["text"] and edl["cold_open"]["text"] not in text and "something private" in text


@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
def test_why_a_private_line_opens_the_video_is_not_told_either(tmp_path, capsys, monkeypatch, private):
    """The reason names what makes the line strong, and that can be the number in it."""
    ctx = open_ctx(tmp_path, **(ALL if private else {}))
    path = ctx.w("salience.json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    for row in doc["sentences"]:
        row["cues"] = ["number: 4711"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    told = Told(ctx, capsys, monkeypatch)
    edl, _, _ = open_build(ctx)
    assert "cold_open" in edl and ("4711" in told.text(edl)) is not private


@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
def test_a_private_phrase_that_cannot_open_the_video_is_not_told(tmp_path, capsys, monkeypatch, private):
    phrase = "the instrument works in orbit"  # it opens the edit already, so a warning says why not
    ctx = open_ctx(tmp_path, **{**(ALL if private else {}), "cut.cold_open": phrase})
    told = Told(ctx, capsys, monkeypatch)
    text = told.text(open_build(ctx)[0])
    assert "no cold open" in text and (phrase in text) is not private


@pytest.mark.parametrize(
    ("phrase", "private"), [("the instrument works", "orbit"), ("call Bob", "bob")], ids=["in a private line", "private itself"]
)
def test_either_makes_an_opening_phrase_private(tmp_path, capsys, monkeypatch, phrase, private):
    ctx = open_ctx(tmp_path, **{**ALL, "scan.words": [private], "cut.cold_open": phrase})
    told = Told(ctx, capsys, monkeypatch)
    text = told.text(open_build(ctx)[0])
    assert "no cold open" in text and phrase not in text


def test_a_sentence_the_scan_dropped_is_named_by_nothing_else(tmp_path):
    """It cannot be brought back, so no warning may say how, and none may say why else it is out."""
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 9.02)
    edl = build_edl(ctx, prohibit={2})
    assert not [w for w in edl["warnings"] if ("sentence 2" in w and "restricted" not in w) or "And so we" in w]


def test_a_made_up_sentence_the_scan_dropped_is_not_told(tmp_path, monkeypatch):
    from .test_loud_moments import MADE_UP, _with_made_up

    ctx, edl = _with_made_up(tmp_path, monkeypatch, MADE_UP["over and over"])
    assert any("sentence 3" in w for w in edl["warnings"])
    edl = build_edl(ctx, prohibit={3, 4, 5, 6})
    assert (
        not [
            w
            for w in edl["warnings"]
            if ("sentence" in w and "restricted" not in w and "next to" not in w) or "use the data" in w
        ]
        and "unsure" not in edl
    )


def test_the_review_texts_leave_out_what_the_scan_dropped(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx, prohibit={1})
    ctx.w("scan.json").write_text(
        json.dumps(
            {
                "schema": "rushes.scan/1",
                "enabled": True,
                "policy": "cut",
                "hits": [],
                "review": [],
                "redacted": [],
                "dropped_sentences": [1],
            }
        ),
        encoding="utf-8",
    )
    pack = review_pack.build(ctx.outdir, take=Path(tmp_path))
    (row,) = [r for r in pack["removed"] if r["sid"] == 1]
    assert row["reasons"] == ["scan"] and "second" not in row["text"]
    folder = ctx.w("draft")
    assert all("second point" not in (folder / f"review.{x}").read_text(encoding="utf-8") for x in ("json", "md"))
    edl = json.loads(ctx.w("edl.json").read_text(encoding="utf-8"))
    transcript = review._transcript_md(ctx.outdir, edl)
    assert "second point" not in transcript and "Hello there everyone." in transcript


def test_the_outside_program_is_started_once_on_a_clean_take(tmp_path, monkeypatch):
    """It takes a moment to start: a long take must not pay that for every sentence."""
    from rushes.stages import scan

    asked = []
    monkeypatch.setattr(scan, "gitleaks", lambda text: asked.append(text) or [])
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 9.02)
    ctx.profile.values.update({"scan.enabled": True, "scan.secrets": True})
    build_edl(ctx)
    assert len(asked) == 1
    monkeypatch.setattr(scan, "gitleaks", lambda text: [{"rule": "x"}] if "second" in text else [])
    assert build_edl(ctx)["private"] == [1]


def test_a_word_in_a_note_about_a_join_is_looked_up_by_its_time(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    words = [{"i": 0, "w": "code", "t0": 1.0, "t1": 1.5}, {"i": 1, "w": "code", "t0": 8.0, "t1": 8.5}]
    sents = [{"id": k, "w0": k, "w1": k, "text": "code"} for k in (0, 1)]
    quotes = Quotes(ctx, sents, {1}, words)
    assert quotes.near("code", 1.52) == "'code'" and quotes.near("code", 8.47) == "(private)"


@pytest.mark.parametrize("scan_ran", [True, False])
@pytest.mark.parametrize("on_hit", ["fail", "warn", "cut"])
def test_no_review_text_quotes_a_private_sentence_that_is_out(tmp_path, on_hit, scan_ran):
    """The scan asks the person to cut it: after that it was quoted in full."""
    from rushes.stages import scan

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0, edits={"cut": [1]})
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": on_hit, "scan.ocr": False})
    edl = build_edl(ctx)
    if scan_ran:
        scan.scan(ctx)
    pack = review_pack.build(ctx.outdir, take=Path(tmp_path))
    assert "second point" not in json.dumps(pack) + ctx.w("draft/review.md").read_text(encoding="utf-8")
    assert "second point" not in review._transcript_md(ctx.outdir, edl)


def test_a_doubtful_private_sentence_is_listed_without_its_words(tmp_path, monkeypatch):
    from .test_loud_moments import REAL, _with_made_up

    ctx, edl = _with_made_up(tmp_path, monkeypatch, REAL["a chant"], **{**ALL, "scan.words": ["music"]})
    rows = review_pack.build(ctx.outdir, take=Path(tmp_path))["unsure"]
    assert len(rows) == 3 == len(edl["unsure"]) and all("music" not in r["text"] for r in rows)


def _patched(monkeypatch, name, change):
    """The cut's function ``name`` with what it gives changed by ``change(result, args, kwargs)``."""
    from rushes.stages import cut

    real = getattr(cut, name)
    monkeypatch.setattr(cut, name, lambda *a, **k: change(real(*a, **k), a, k))


def _breaths(got, a, _k):
    word = a[1][2]
    note = {"word": word["w"], "t": word["t1"]}
    a[10].append(note | {"breath_s": 0.01, "wanted_s": 0.15})
    a[10].append(note | {"kind": "untrim", "untrimmed": [3], "kept": a[1][3]["w"]})
    a[10].extend(note | {"kind": "end", "release_s": s, "wanted_s": 0.2} for s in (0.1, -0.1))
    return got


def _scene(got, _a, _k):
    return [w | {"t1": w["t1"] - 0.05} if w["i"] == 2 else w for w in got]


@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
@pytest.mark.parametrize(
    ("name", "change", "what"),
    [
        ("protect_joins", _breaths, ("short breath", "kept trim", "overlapping speech", "short release")),
        ("voiced_words", _scene, ("at the scene cut",)),
        ("validate", lambda got, a, k: (got[0], [*got[1], f"validator says {k['say'](a[1][2])}"]), ("validator says",)),
        ("_word_conflicts", lambda got, a, _k: [*got, (0, f"conflict at {a[6](a[1][2])}")], ("conflict at",)),
    ],
    ids=["joins", "scene cut", "validator", "conflicts"],
)
def test_the_notes_about_single_words_do_not_quote_them(tmp_path, capsys, monkeypatch, name, change, what, private):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values.update(ALL if private else {"scan.enabled": True, "scan.words": []})
    told = Told(ctx, capsys, monkeypatch)
    _patched(monkeypatch, name, change)
    text = told.text(build_edl(ctx))
    assert all(w in text for w in what)
    assert bool(_quoted(ctx, text)) is not private, text


@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
def test_a_left_over_word_and_a_trimmed_one_are_not_quoted(tmp_path, capsys, monkeypatch, private):
    from rushes import single_words

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values.update(ALL if private else {"scan.enabled": True, "scan.words": []})
    told = Told(ctx, capsys, monkeypatch)
    monkeypatch.setattr(single_words, "reasons", lambda *a, **k: {0: "it is left over"})
    row = {"action": "cut", "explanation": "too short to stand alone", "w0": 6, "w1": 6, "words": ["second"], "id": "trim:x"}
    _patched(monkeypatch, "write_trims", lambda got, a, _k: a[1].append(row) or got)
    text = told.text(build_edl(ctx))
    assert "it is left over" in text and "too short to stand alone" in text
    assert ("Hello there everyone." in text) is not private and ("['second']" in text) is not private, text


def test_a_private_sentence_that_plays_is_not_quoted_in_the_review_text(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    edl = build_edl(ctx)
    assert 1 in edl["kept_sentences"] and edl["private"] == [1]
    pack = review_pack.build(ctx.outdir, take=Path(tmp_path))
    assert any("second" in c["text"] for c in pack["cuts"])  # the studio edits what plays by its words
    text = ctx.w("draft/review.md").read_text(encoding="utf-8")
    assert "second" not in text and "Hello there everyone." in text
    cue = {"t0": pack["cuts"][-1]["out0"] + 0.5, "t1": pack["cuts"][-1]["out0"] + 1.0, "text": "second"}
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    assert "second" not in str(review_pack.without_private(pack | {"captions": [cue]}, edl, sents)["captions"])


def _chapters(ctx, chapters, **settings):
    """The review texts of an edit with these planned chapters: ``[(sentence id, title)]``."""
    plan = {"schema": "rushes.plan/1", "topic": "", "source": "llm", "chapters": [{"id": i, "title": t} for i, t in chapters]}
    ctx.w("plan.json").write_text(json.dumps(plan), encoding="utf-8")
    ctx.profile.values.update({"plan.min_chapters": 1, "plan.chapter_min_gap": 0.5, **settings})
    edl = build_edl(ctx)
    pack = review_pack.build(ctx.outdir, take=Path(ctx.take))
    return edl, pack, ctx.w("draft/review.md").read_text(encoding="utf-8")


WHOLE = [*TAKE[:8], ("Here", 8.0, 8.3), ("we", 8.4, 8.6), ("end.", 8.7, 9.4)]
TITLE = "Call Zebulon about the merger"


@pytest.mark.parametrize("cut", [[], [1]], ids=["it plays", "it is out"])
@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
def test_a_chapter_title_made_of_a_private_sentence_is_not_quoted(tmp_path, private, cut):
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0, edits={"cut": cut})
    ctx.profile.values.update({**ALL, "scan.words": ["second"] if private else [], "scan.on_hit": "warn"})
    edl, pack, text = _chapters(ctx, [(0, "Hello there"), (1, TITLE), (2, "The end of it")])
    assert TITLE in [c["title"] for c in edl["chapters"]] == [c["title"] for c in pack["chapters"]]  # the video keeps it
    assert (TITLE in text) is not private
    assert "Hello there" in text and ("The end of it" in text or cut)  # its title moved on to the last sentence


def test_a_title_is_hidden_when_the_private_sentence_comes_later_in_its_chapter(tmp_path):
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    _, _, text = _chapters(ctx, [(0, TITLE), (2, "The end of it")])
    assert TITLE not in text and "The end of it" in text


@pytest.mark.parametrize("cut", [[], [1]], ids=["it plays", "it is out"])
@pytest.mark.parametrize("private", [True, False], ids=["private", "nothing private"])
def test_a_chapter_that_is_too_short_is_told_without_a_private_title(tmp_path, capsys, monkeypatch, private, cut):
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0, edits={"cut": cut})
    ctx.profile.values.update({**ALL, "scan.words": ["second"] if private else [], "scan.on_hit": "warn"})
    monkeypatch.setattr("rushes.stages.cut.lint_chapters", lambda chs, *_: [f"chapter '{c['title']}' is short" for c in chs])
    told = Told(ctx, capsys, monkeypatch)
    edl, _, text = _chapters(ctx, [(0, "Hello there"), (1, TITLE), (2, "The end of it")])
    all_of_it = told.text(edl) + text
    assert "chapters dropped" in all_of_it and "'Hello there' is short" in all_of_it
    assert (TITLE in all_of_it) is not private


def test_what_is_drawn_from_a_private_sentence_is_not_quoted(tmp_path):
    """A card, a quote, an insert and a Short made of its words stand in the same text."""
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    edl = build_edl(ctx)
    pack = review_pack.build(ctx.outdir, take=Path(tmp_path))
    at = next(c for c in pack["cuts"] if 1 in c["sids"])
    said = {"out0": at["out0"] + 1.0, "out1": at["out0"] + 2.0, "src": None}
    clear = {"out0": 0.0, "out1": 0.2, "src": None}
    more = lambda n, x, w: {"n": n, "id": f"x:{n}", "stale": False, **x, "reason": f"link '{w}'"}  # noqa: E731
    rows = {
        "graphics": [more(k, x, w) | {"template": "t", "params": {"title": w}} for k, (x, w) in enumerate([(said, "secret"), (clear, "open")])],
        "broll": [more(k, x, w) | {"insert": "clip", "layout": "full", "phrase": w} for k, (x, w) in enumerate([(said, "secret"), (clear, "open")])],
        "cards": [more(k, x, w) | {"phrase": w, "url": "https://example.org"} for k, (x, w) in enumerate([(said, "secret"), (clear, "open")])],
        "shorts": [more(k, x, w) | {"fit": "blur", "text": w} for k, (x, w) in enumerate([(said, "secret"), (clear, "open")])],
    }  # fmt: skip
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    text = review_pack.markdown(review_pack.without_private(pack | rows, edl, sents))
    assert "secret" not in text and text.count("open") == 6


@pytest.mark.parametrize("how", ["scan", "by hand"])
def test_the_notes_of_the_storyboard_do_not_quote_a_private_line(tmp_path, how):
    from rushes.artifacts import read_artifact
    from rushes.storyboard import bind, pins

    from .test_storyboard_bind import approved, part

    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0, edits={"cut": [1] if how == "by hand" else []})
    ctx.profile.values.update({**ALL, "scan.words": ["second"]})
    doc = approved([part(1, 2.0, 6.9), part(2, 8.0, 9.4)], WHOLE)
    words, ing = read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, ing)))
    build_edl(ctx, prohibit={1} if how == "scan" else None)
    text = (ctx.work / "followed" / "cut.json").read_text(encoding="utf-8")
    assert "is left out" in text and "second" not in text and "Here is the" not in text


def test_every_note_about_a_private_moment_is_hidden(tmp_path):
    """By its time in the edit, by its place in the recording, or by the title of a private chapter in it."""
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    edl, pack, _ = _chapters(ctx, [(0, "Hello there"), (1, TITLE), (2, "The end of it")])
    at = next(c for c in pack["cuts"] if 1 in c["sids"])["out0"]
    base = {"n": 1, "id": "x:1", "stale": False}
    seen, early = {"out0": at + 1.0, "out1": at + 1.5}, {"out0": 0.0, "out1": 0.2}
    rows = {
        "sound": [base | {"out0": 9.0, "out1": None, "kind": "sfx", "choice": "pop", "reason": "punchline: Here is the second point."},
                  base | seen | {"kind": "sfx", "choice": "drum", "reason": "punchline: SECRET"},
                  base | {"out0": None, "out1": None, "kind": "music", "choice": "none", "reason": "music is off"}],
        "layout": [base | seen | {"reason": "face for direct address: 'SECRET'"}, base | early | {"reason": f"section '{TITLE}'"}],
        "moves": [base | seen | {"kind": "push-in", "scale0": 1.0, "scale1": 1.1, "reason": "SECRET"}],
        "overlays": [base | seen | {"owner": "x", "corner": "br", "reason": "SECRET"}],
        "cards": [base | early | {"src": 5.5, "phrase": "SECRET", "url": "https://example.org/SECRET", "reason": "SECRET"}],
        "graphics": [base | early | {"src": None, "template": "t", "params": {"title": f"Next: {TITLE}"}, "reason": "chapter 2"}],
        "trims": [base | {"src0": 5.5, "src1": 5.7, "reason": "filler", "action": "cut", "text": "SECRET"}],
    }  # fmt: skip
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    assert "SECRET" in review_pack.markdown(pack | rows) and TITLE in review_pack.markdown(pack | rows)
    text = review_pack.markdown(review_pack.without_private(pack | rows, edl, sents))
    assert "second point" not in text  # its sound comes after the sentence
    assert "SECRET" not in text and TITLE not in text and "music is off" in text


def test_a_title_without_a_sentence_or_over_a_private_moment_is_hidden(tmp_path):
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    edl, pack, _ = _chapters(ctx, [(0, "Hello there")])
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    (row,) = pack["chapters"]
    unknown = [row | {"plan_sid": None, "sid": None, "t": pack["runtime"]}]
    moved = [row | {"plan_sid": 2, "sid": 2, "t": 0.0}]  # a storyboard plays the private sentence in the last one's chapter
    for rows in (unknown, moved):
        assert review_pack.without_private(pack | {"chapters": rows}, edl, sents)["chapters"][0]["title"] == review_pack.PRIVATE


def test_a_chapter_too_short_hides_a_private_sentence_later_in_it(tmp_path, monkeypatch):
    ctx = _cut_ctx(tmp_path, WHOLE, [*VOICE[:2], (8.0, 9.4)], 12.0)
    ctx.profile.values.update({**ALL, "scan.words": ["second"], "scan.on_hit": "warn"})
    monkeypatch.setattr("rushes.stages.cut.lint_chapters", lambda chs, *_: [f"chapter '{c['title']}' is short" for c in chs])
    edl, _, _ = _chapters(ctx, [(0, TITLE), (2, "The end of it")])
    (said,) = [w for w in edl["warnings"] if w.startswith("chapters dropped")]
    assert TITLE not in said and "The end of it" in said
