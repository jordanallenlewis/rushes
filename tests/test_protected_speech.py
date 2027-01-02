"""Complete statements that sound like another take or a direction to the editor."""

import json

import pytest

from rushes import script_takes
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages.cut import build_edl
from rushes.stages.retakes import flag_sentences, retakes

from .conftest import heard_voice
from .test_script_takes import recording
from .test_storyboard_bind import heard

PRICES = ["The price was $10 in March.", "The price was $20 in April."]
RECIPE = ["Why?", "Take two cups of flour.", "Add eggs."]
CHARGE = ["Your new card will not be charged extra.", "Your new card will be charged extra."]


def recording_ctx(tmp_path, texts, *, script="", edits=None):
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("base", hardware="cpu"))
    words, sents, clips, _ = recording({"a.mp4": [[text] for text in texts]})
    ingest = {"main": "a.mp4", "duration": clips[0]["t1"], "fps": 30, "width": 320, "height": 180}
    write_artifact(ctx.w("ingest.json"), "ingest", ingest)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "confirmed": "en"})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    if script:
        ctx.profile.values["retakes.script"] = "script.txt"
        (tmp_path / "script.txt").write_text(script)
    if edits:
        write_artifact(ctx.take / "edits.json", "edits", edits)
    ctx.stage = "retakes"
    return ctx


def run(ctx):
    retakes(ctx)
    return read_artifact(ctx.w("flags.json"), "flags", unwrap=False)


@pytest.mark.parametrize(
    ("texts", "reasons"),
    [
        (PRICES, ["number", "date"]),
        (["We start on Monday.", "We start on Tuesday."], ["date"]),
        (["The new price is ten dollars.", "The new price is twelve dollars."], ["number"]),
        (CHARGE, ["negation"]),
        (["Now we should not heat it but stir it.", "Now we should heat it but not stir it."], ["negation"]),
        (["The reading is −1.5 degrees.", "The reading is +1.5 degrees."], ["number"]),
        (["The price was $1.50.", "The price was $150."], ["number"]),
        (["The dose is .5 grams.", "The dose is 5 grams."], ["number"]),
        (["We use exactly 1/2 cup.", "We use exactly 1/3 cup."], ["number"]),
        (["We start on 2026-03-01.", "We start on 2026-04-01."], ["number", "date"]),
        (["We ship it if paid.", "We ship it if approved."], ["condition"]),
        (["We apply the gold first.", "We apply the white next."], ["step"]),
        (["We apply the gold first, then white.", "We apply the white first, then gold."], ["step"]),
    ],
)
def test_complete_comparisons(tmp_path, texts, reasons):
    doc = run(recording_ctx(tmp_path, texts))
    assert doc["flags"] == {}
    assert doc["protected"] == [{"rule": "retake", "sids": [0], "against": [1], "reasons": reasons}]


def test_measure_is_not_editor_talk(tmp_path):
    doc = run(recording_ctx(tmp_path, RECIPE))
    assert doc["flags"] == {}
    assert doc["protected"] == [{"rule": "editor", "sids": [1], "reasons": ["instruction"]}]


def test_chosen_instruction_overrides_editor_flag():
    words, sents, clips, at = recording({"a.mp4": [[text] for text in RECIPE]})
    plan = script_takes.match([RECIPE[1]], words, sents, clips, takes=[{"line": 1, "t": at["a.mp4", 1][1]}])
    assert plan["lines"][0]["by"] == "edits"
    flags = {0: [], 1: ["editor"], 2: []}
    script_takes.apply(flags, plan)
    assert flags[1] == []


def test_script_does_not_drop_a_negation(tmp_path):
    ctx = recording_ctx(tmp_path, CHARGE, script=CHARGE[0])
    ctx.events.start_run(ctx.outdir, ["retakes"], take="test", profile=ctx.profile.name)
    ctx.events.stage_start("retakes")
    doc = run(ctx)
    ctx.events.close()
    assert doc["flags"] == {}
    assert {"rule": "other_take", "line": 1, "sids": [0], "against": [1], "reasons": ["negation"]} in doc["protected"]
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    choice = next(e for e in events if e.get("message") == "take of line 1")
    assert not choice.get("rejected") and "Review" in choice["reason"]


def test_spoken_comparison_can_miss_the_script_coverage_threshold(tmp_path):
    doc = run(recording_ctx(tmp_path, PRICES, script=PRICES[1]))
    row = doc["script"]["lines"][0]
    assert not row["attempts"][0]["complete"] and row["chosen"] == 1
    assert doc["flags"] == {}
    assert "Review" in row["why"]


@pytest.mark.parametrize("choice", [0, 1])
def test_explicit_take_still_wins(tmp_path, choice):
    t = recording({"a.mp4": [[text] for text in CHARGE]})[3]["a.mp4", choice][1]
    doc = run(recording_ctx(tmp_path, CHARGE, script=CHARGE[0], edits={"takes": [{"line": 1, "t": t}]}))
    assert doc["script"]["lines"][0]["chosen"] == choice
    assert "other_take" in doc["flags"][str(1 - choice)] and str(choice) not in doc["flags"]
    assert "protected" not in doc


def test_real_restarts_and_markers_still_go():
    texts = ["The price was", PRICES[0], PRICES[0], "Oops.", "Take two.", "Take two cups of flour. Cut that."]
    sents = [{"id": 10 + i, "text": text} for i, text in enumerate(texts)]
    flags = flag_sentences(sents, set(), [r"\btake two\b", r"\bcut that\b"])
    assert flags == {10: ["retake"], 11: ["retake"], 12: [], 13: ["editor"], 14: ["editor"], 15: ["editor"]}


@pytest.mark.parametrize("scripted", [False, True])
def test_cut_plays_the_comparison_and_the_instruction(tmp_path, scripted):
    texts = PRICES + RECIPE
    t = recording({"a.mp4": [[text] for text in texts]})[3]["a.mp4", 3][1]
    ctx = recording_ctx(
        tmp_path, texts, script=RECIPE[1] if scripted else "", edits={"takes": [{"line": 1, "t": t}]} if scripted else {}
    )
    heard_voice(ctx.w("voice.wav"), read_artifact(ctx.w("ingest.json"), "ingest")["duration"])
    doc = run(ctx)
    assert not doc["flags"]
    if scripted:
        assert doc["script"]["lines"][0]["by"] == "edits"
    ctx.stage = "cut"
    assert heard(build_edl(ctx), read_artifact(ctx.w("words.json"), "words")) == " ".join(texts)
