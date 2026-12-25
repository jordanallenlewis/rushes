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


def test_only_what_is_quoted_is_looked_at(tmp_path, monkeypatch):
    """The scan's rules may start a program per sentence: a long take without warnings must not pay for that."""
    from rushes.stages import scan

    asked = []
    monkeypatch.setattr(scan, "transcript_hits", lambda _ctx, sents: asked.append(len(sents)) or {})
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values["cut.end_complete_within_s"] = 0.0
    build_edl(ctx)
    assert sum(asked) <= 1
    sents = [{"id": 0, "w0": 0, "w1": 0, "text": "one"}]
    quotes = Quotes(ctx, sents, set())
    assert quotes.sentence(0) == quotes.sentence(0) == "'one'" and quotes.word({"i": 0, "w": "one"}) == "'one'"
    assert Quotes(ctx, sents, {0}).word({"i": 0, "w": "one"}) == "(private)"
