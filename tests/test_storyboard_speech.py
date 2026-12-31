"""Checks on the first 30 seconds of the sample, including what another transcript can hear there."""

import json
import re

import pytest

from rushes import pipeline, privacy
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import captions, cut, scan
from rushes.storyboard import approve, bind, check, pins
from rushes.storyboard.board import spell
from rushes.storyboard.follow_cut import PRIVATE
from rushes.util import run

from .conftest import SAMPLE, became, has_ffmpeg
from .test_edges import _cut_ctx
from .test_storyboard_bind import approved, part, rows_of

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    transcript = json.loads((SAMPLE / "transcript.json").read_text())
    quick = [(w["w"], w["t0"], w["t1"]) for w in transcript["words"] if w["t1"] <= 30]
    assert len(quick) == 64

    def make(*, edits=None, chapters=False, change=None, spelling=None, opening=False):
        words = quick.copy()
        if change:
            change(quick, words)
        ctx = _cut_ctx(tmp_path, words, [], 30, edits=edits)
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(SAMPLE / "take.mp4"),
                "-t",
                "30",
                "-c",
                "copy",
                str(tmp_path / "take.mp4"),
                "-t",
                "30",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(ctx.w("voice.wav")),
            ]
        )
        ctx.own = dict((edits or {}).get("profile") or {})  # as a run takes them from edits.json
        ctx.profile.values.update(
            ctx.own
            | {
                "plan.chapter_min_gap": 2,
                "scan.secrets": False,
                "scan.pii": False,
                "scan.ocr": False,
                "scan.words": ["sample"],
                "scan.on_hit": "cut",
                "scan.enabled": True,
            }
        )
        parts = [part(1, 0, 8.74), part(2, 9.42, 17.84), part(3, 21.16, 29.68)]
        if opening:
            parts.insert(0, part(4, 0, 2.6, again=True))
        doc = ctx.approved = approved(parts, quick)
        if chapters:
            doc["chapters"] = [{"beat": p["id"], "title": f"Chapter {p['n']}"} for p in parts]
        if spelling:
            doc["spelling"] = [{"heard": k, "write": v} for k, v in spelling.items()]
        ing = read_artifact(ctx.w("ingest.json"), "ingest")
        rows = bind.fit(doc, read_artifact(ctx.w("words.json"), "words"), ing)
        write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", doc)
        pins.write(ctx.work, bind.pins_of(doc, rows, ing), doc)
        cut.build_edl(ctx)
        return ctx

    return make


def judge(ctx, owner="cut"):
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("ingest", "words", "edl", "sentences", "trims")}
    docs.update(edits=ctx.edits(), run=ctx.outdir)
    said = {"cut": rows_of(ctx)}
    if owner == "captions":
        docs["words_out"] = read_artifact(ctx.w("words_out.json"), "words_out")
        said["captions"] = rows_of(ctx, owner)
    result = check.match(ctx.approved, docs, said, None, {})
    assert bool(check.missing(ctx, owner, ctx.approved)) == bool(result["faults"]), result["text"]
    return result


OFF = {"chapters": [], "profile": {"plan.chapters": False}}  # what Review writes when the last chapter is taken out


@pytest.mark.parametrize("edits", [None, {}, {"keep": [0]}, {"schema": "rushes.edits/2", "keep": [1]}, {"chapters": []}, OFF])
def test_only_the_switch_turns_approved_chapters_off(sample, edits):
    """An empty list alone says nothing: undoing the last change leaves one."""
    ctx = sample(chapters=True, edits=edits)
    chapters = read_artifact(ctx.w("edl.json"), "edl")["chapters"]
    off = edits is OFF
    assert [c["t"] for c in chapters] == ([] if off else [0, 7.84, 16.18])
    report = judge(ctx)
    assert not report["faults"]
    asks = [a for a in pins.asks(ctx, "cut") if "chapter" in a["key"]]
    assert len(asks) == 3
    assert {report["states"][a["key"]] for a in asks} == ({"off"} if off else {"done"})


@pytest.mark.parametrize("change", [{"t": 3.10}, {"id": 0, "t": 3.10}])
def test_a_chapter_at_another_moment_is_noted_and_stops_nothing(sample, change):
    ctx = sample(chapters=True)
    assert not judge(ctx)["faults"]
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["chapters"][1].update(change)
    write_artifact(ctx.w("edl.json"), "edl", edl)
    report = judge(ctx)
    (moved,) = report["differences"]
    assert moved["state"] == "adjusted" and moved["part"] == 2 and not report["faults"]


@pytest.mark.parametrize("policy", ["fail", "warn", "cut"])
def test_skipped_scan_never_restores_private_speech(sample, policy):
    ctx = sample(edits={"keep": [0]})
    scan.scan(ctx)
    assert privacy.prohibited_spans(ctx) == [(0.9, 2.58)]
    ctx.profile.values.update({"scan.on_hit": policy, "stages.skip": ["scan"]})
    edl = cut.build_edl(ctx)
    assert all(p["src0"] >= 2.58 or p["src1"] <= 0.9 for p in edl["pieces"])
    assert judge(ctx)["faults"]
    assert approve.Gate(ctx, "ask").after(ctx, "cut")


@pytest.mark.parametrize("damaged", [False, True])
@pytest.mark.parametrize("off", [{"scan.words": []}, {"scan.enabled": False}])
def test_private_speech_stays_out_when_nothing_else_is_left(sample, damaged, off):
    """No scan in this run, every other sentence taken out in Review, and damaged picture in a pause (#1337): the cut is
    refused, it does not fill the video with what an earlier scan took out."""
    ctx = sample()
    scan.scan(ctx)
    assert privacy.prohibited_spans(ctx) == [(0.9, 2.58)]
    if damaged:
        rows = [{"t0": 8.9, "t1": 9.3, "frame": 267, "frames": 12, "fps": 30.0, "kinds": ["black"]}]
        doc = {"schema": "rushes.analysis/1", "rushes": {"main": {"damaged": rows}}}
        ctx.w("analysis.json").write_text(json.dumps(doc))
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    others = [s["id"] for s in sents if s["id"] not in privacy.scan_drops(ctx, sents)]
    (ctx.take / "edits.json").write_text(json.dumps({"cut": others}))
    ctx.profile.values.update(off | {"stages.skip": ["scan"]})
    with pytest.raises(cut.StageFailed):
        cut.build_edl(ctx)
    assert privacy.prohibited_spans(ctx) == [(0.9, 2.58)]


def test_clearing_a_privacy_match_restores_the_editable_timeline(sample):
    ctx = sample()
    before = read_artifact(ctx.w("edl.json"), "edl")
    scan.scan(ctx)
    assert not any(ctx.o(name).exists() for name in privacy.EXPORTS)
    ctx.profile.values["scan.words"] = []
    assert cut.build_edl(ctx)["scan_dropped"] == [0]
    gate = ctx._shared["storyboard"] = approve.Gate(ctx, "ask")
    gate.scan_pending = True
    assert gate.after(ctx, "cut") is None
    scan.scan(ctx)
    assert not privacy.restricted(ctx)
    assert read_artifact(ctx.w("edl.json"), "edl")["pieces"] == before["pieces"]
    assert any(ctx.o(name).is_file() for name in privacy.EXPORTS)
    assert gate.after(ctx, "scan") is None


def test_with_the_scan_turned_off_private_words_stay_out(sample):
    ctx = sample(edits={"keep": [0]})
    scan.scan(ctx)
    ctx.profile.values["scan.enabled"] = False
    for _ in range(2):  # the next run reads what this one wrote
        scan.scan(ctx)
        assert privacy.prohibited_spans(ctx) == [(0.9, 2.58)]
        edl = cut.build_edl(ctx)
        assert all(p["src0"] >= 2.58 or p["src1"] <= 0.9 for p in edl["pieces"])


def test_an_opening_with_something_private_waits_for_the_next_scan(sample):
    """The rule is taken away, as the message says: the cut then leaves the decision to the scan, which clears it."""
    ctx = sample(opening=True)
    gate = ctx._shared["storyboard"] = approve.Gate(ctx, "ask")
    gate.scan_pending = True
    assert gate.after(ctx, "cut") is None and read_artifact(ctx.w("edl.json"), "edl").get("cold_open")
    scan.scan(ctx)
    assert "privacy scan" in gate.after(ctx, "scan").fix
    ctx.profile.values["scan.words"] = []
    cut.build_edl(ctx)
    first = [r for r in read_artifact(ctx.w("followed/cut.json"), "followed")["rows"] if r["id"].endswith("4")]
    assert [r["why"] for r in first] == [PRIVATE]
    assert gate.after(ctx, "cut") is None
    scan.scan(ctx)
    assert gate.after(ctx, "scan") is None and read_artifact(ctx.w("edl.json"), "edl").get("cold_open")


@pytest.mark.parametrize("more", [{}, {"stages.skip": ["scan"]}, {"scan.enabled": False}])
def test_the_cut_waits_only_for_a_scan_that_will_run(sample, monkeypatch, more):
    ctx = sample()
    scan.scan(ctx)
    ctx.profile.values |= {"scan.words": [], **more}
    cut.build_edl(ctx)
    gate = approve.Gate(ctx, "ask")
    monkeypatch.setattr(approve, "open_run", lambda _ctx: gate)
    monkeypatch.setattr("rushes.sched.Executor", lambda *_a, **_k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        pipeline._run(ctx, None, None, False, None)
    held = gate.after(ctx, "cut")
    assert (held is None) == (not more) == bool(gate.scan_pending)
    assert not more or "what counts as private" in held.fix


@pytest.mark.parametrize(
    "edits,ok",
    [
        ({"cut": [0]}, True),
        ({"cut_words": ["word:main:900-2580"]}, True),
        ({"cut_words": ["word:main:900-1280"]}, False),
        ({"cut": [1]}, False),
    ],
)
def test_privacy_and_review_can_remove_the_same_speech(sample, edits, ok):
    ctx = sample(edits=edits)
    scan.scan(ctx)
    assert privacy.prohibited_spans(ctx) == [(0.9, 2.58)]
    assert (not judge(ctx)["faults"]) == ok
    assert (approve.Gate(ctx, "ask").after(ctx, "scan") is None) == ok


def _srt(ctx):
    captions.captions(ctx)
    return " ".join(ctx.o("captions.srt").read_text().split())


@pytest.mark.parametrize(
    "spelling,line,expected,n",
    [
        ({"trail": "trial"}, "Trail running starts before the trail.", "Trail running starts before the trial.", 1),
        (
            {"Roshes": "Rushes", "roshes": "Rushes"},
            "Roshes starts and roshes ends here.",
            "Rushes starts and Rushes ends here.",
            2,
        ),
        ({"rat": "cat"}, "Rats or rats and one rat.", "Rats or rats and one cat.", 1),
        ({"dotnet": ".NET"}, "We like dotnet a lot here.", "We like .NET a lot here.", 1),
        ({"yahoo": "Yahoo!"}, "We ask yahoo, then go home.", "We ask Yahoo!, then go home.", 1),
    ],
)
def test_only_preview_spelling_occurrences_are_assigned(sample, spelling, line, expected, n):
    def change(quick, words):
        for i, w in enumerate(line.split()):
            quick[i] = words[i] = (w, *quick[i][1:])

    assert spell(line, spelling) == expected
    ctx = sample(change=change, spelling=spelling)
    _srt(ctx)
    assert len(pins.asks(ctx, "captions")) == n
    shown = read_artifact(ctx.w("words_out.json"), "words_out")
    assert " ".join(w[2] for w in shown[:6]) == expected
    assert not judge(ctx, "captions")["faults"]


def test_a_number_that_belongs_to_a_name_stays_as_it_was_heard(sample):
    def change(quick, words):
        quick[2:4] = [("Apollo", 1.44, 1.84), ("eleven", 1.94, 2.26)]
        words[2:4] = [("Apollo", 1.44, 1.84), ("11", 1.94, 2.26)]

    ctx = sample(change=change, spelling={"Apollo eleven": "Apollo Eleven"})
    said = re.sub(r"\s*\d+ [\d:,]+ --> [\d:,]+", "", _srt(ctx))  # one cue may end after Apollo
    assert "Welcome to Apollo 11" in said and "Eleven" not in said
    assert not judge(ctx, "captions")["faults"]


def test_a_syllable_of_an_approved_name_is_not_a_filler(sample):
    def change(quick, words):
        quick[2:5] = [("Ambar", 1.44, 1.84), ("today", 1.94, 2.26)]
        words[2:5] = [("um", 1.44, 1.56), ("bar", 1.64, 1.84), ("today", 1.94, 2.26)]

    ctx = sample(change=change, spelling={"Ambar": "Amber"})
    assert "Welcome to Amber" in _srt(ctx)
    assert not judge(ctx, "captions")["faults"]


@pytest.mark.parametrize(
    "first,last,expected",
    [
        ("not", "Kathryn", "not Catherine"),
        ("Ka-", "Katherine", "Catherine"),
        ("Kath-", "Kathryn", "Catherine"),
        ("not", "yesterday", "not yesterday"),
    ],
)
def test_spelling_preserves_neighbouring_meaning_and_does_not_guess(sample, first, last, expected):
    def change(quick, words):
        prefix = [("It", 0.9, 1.28), ("was", 1.34, 1.38)]
        suffix = [("who", 1.94, 2.26), ("spoke.", 2.34, 2.58)]
        quick[:6] = [*prefix, ("Katherine", 1.44, 1.84), *suffix]
        words[:6] = [*prefix, (first, 1.44, 1.56), (last, 1.64, 1.84), *suffix]

    ctx = sample(change=change, spelling={"Katherine": "Catherine"})
    assert expected in _srt(ctx)
    result = judge(ctx, "captions")
    assert not result["faults"]
    if last == "yesterday":
        (row,) = rows_of(ctx, "captions")
        assert became(row) == "adjusted" and row["note"]
        assert result["differences"][0]["state"] == "adjusted"


@pytest.mark.parametrize("start", [0.51, 0.52])
def test_a_restart_may_move_the_caption_before_the_original_word(sample, start):
    def change(quick, words):
        words.insert(0, ("Wel-", start, 0.78))

    ctx = sample(change=change, spelling={"Welcome": "Wellcome"})
    assert "Wellcome to" in _srt(ctx)
    assert not judge(ctx, "captions")["faults"]
    shown = read_artifact(ctx.w("words_out.json"), "words_out")
    for replacement in (["wrong"], []):
        altered = [[*shown[0][:2], w] for w in replacement] + shown[1:]
        write_artifact(ctx.w("words_out.json"), "words_out", altered)
        assert judge(ctx, "captions")["faults"] == 1


def test_a_reversed_cut_stops_at_the_cut(sample):
    ctx = sample()
    edl = read_artifact(ctx.w("edl.json"), "edl")
    assert not check.missing(ctx, "cut", ctx.approved)
    edl["pieces"] = edl["pieces"][-2:] + edl["pieces"][:-2]
    cut.timeline(edl["pieces"], edl["fps"])
    write_artifact(ctx.w("edl.json"), "edl", edl)
    assert "before part" in " ".join(check.missing(ctx, "cut", ctx.approved))
