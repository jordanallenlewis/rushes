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
        (["Now we should not heat it but stir it.", "Now we should heat it but not stir it."], ["negation"]),
        (["We sold exactly 10 cases for $20.", "We sold exactly 15 cases for $30."], ["number"]),
        (["The plan costs $10 per adult.", "The plan costs $20 per child."], ["number"]),
        (["If it gets hot, turn it down.", "If it gets cold, turn it up."], ["condition"]),
        (["If the room gets bright enough, go outside.", "If the room gets dark, come inside."], ["condition"]),
        (["Our total for March $2.", "Our total for April $3."], ["number", "date"]),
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
    assert doc["flags"] == {"1": ["other_take"]}
    row = doc["script"]["lines"][0]
    assert row["chosen"] == 0 and row["runner_up"] == 1
    assert "protected" not in doc and "corrections" not in doc
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    choice = next(e for e in events if e.get("message") == "take of line 1")
    assert choice["chosen"]["t"] == row["attempts"][0]["t"]
    assert [t["t"] for t in choice["rejected"]] == [row["attempts"][1]["t"]]
    assert choice["reason"] == row["why"] and "script" in row["why"]
    heard_voice(ctx.w("voice.wav"), read_artifact(ctx.w("ingest.json"), "ingest")["duration"])
    ctx.stage = "cut"
    assert heard(build_edl(ctx), read_artifact(ctx.w("words.json"), "words")) == CHARGE[0]


def test_spoken_comparison_can_miss_the_script_coverage_threshold(tmp_path):
    doc = run(recording_ctx(tmp_path, PRICES, script=PRICES[1]))
    row = doc["script"]["lines"][0]
    assert not row["attempts"][0]["complete"] and row["chosen"] == 1
    assert doc["flags"] == {"0": ["retake", "other_take"]}
    assert "script" in row["why"] and "protected" not in doc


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


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("When I started the channel, I had nothing.", "When I started this channel I had nothing at all."),
        ("If you like the idea, try it.", "If you like that idea, just try it."),
        ("We ship it if paid.", "We ship it if fully paid."),
        ("When I started making videos I had nothing.", "When I started doing videos I had nothing at all."),
        ("When I started out, I was nervous.", "When I started out, at first I was nervous."),
        ("Then we put the lid on.", "Then we put that lid on tightly."),
    ],
)
def test_rephrasing_is_not_a_conflict(tmp_path, first, second):
    doc = run(recording_ctx(tmp_path, [first, second]))
    assert doc["flags"] == {"0": ["retake"]}
    assert "protected" not in doc and "corrections" not in doc


@pytest.mark.parametrize(
    ("texts", "reasons"),
    [
        (["We start on Monday.", "We start on Tuesday."], ["date"]),
        (["The total is twenty dollars.", "The total is twenty five dollars."], ["number"]),
        (["The new price is ten dollars.", "The new price is twelve dollars."], ["number"]),
        (CHARGE, ["negation"]),
        (["The reading is −1.5 degrees.", "The reading is +1.5 degrees."], ["number"]),
        (["The price was $1.50.", "The price was $150."], ["number"]),
        (["The dose is .5 grams.", "The dose is 5 grams."], ["number"]),
        (["We use exactly 1/2 cup.", "We use exactly 1/3 cup."], ["number"]),
        (["We start on 2026-03-01.", "We start on 2026-04-01."], ["number", "date"]),
        (["In the end we didn't make it.", "In the end we did make it."], ["negation"]),
        (["We meet on June 30.", "We meet on July 1."], ["number", "date"]),
    ],
)
def test_correction_keeps_the_last_take(tmp_path, texts, reasons):
    doc = run(recording_ctx(tmp_path, texts))
    assert doc["flags"] == {"0": ["retake"]}
    assert doc["corrections"] == [{"sids": [0], "against": [1], "uncertain": True, "reasons": reasons}]
    assert "protected" not in doc
    # With intervening speech the earlier fact must survive even if the opening matches.
    doc = run(recording_ctx(tmp_path, [texts[0], "That was the original plan.", texts[1]]))
    assert doc["flags"] == {} and "corrections" not in doc
    assert doc["protected"] == [{"rule": "retake", "sids": [0], "against": [2], "reasons": reasons}]


@pytest.mark.parametrize("mode", ["last", "best"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "texts",
    [
        CHARGE,
        CHARGE[::-1],
        PRICES,
        ["Doors will open on Monday at noon.", "Doors will open on Friday at noon."],
        ["The price is $1.50 per ticket.", "The price is $150 per ticket."],
    ],
)
def test_script_facts_beat_order_and_score(tmp_path, mode, reverse, texts):
    ctx = recording_ctx(tmp_path, texts[::-1] if reverse else texts, script=texts[0])
    ctx.profile.values["retakes.script_pick"] = mode
    doc = run(ctx)
    row = doc["script"]["lines"][0]
    assert row["chosen"] == int(reverse) and row["runner_up"] == int(not reverse)
    assert set(doc["flags"]) == {str(int(not reverse))}
    assert "other_take" in doc["flags"][str(int(not reverse))]
    assert "protected" not in doc and "corrections" not in doc


def test_matching_facts_can_outweigh_a_cleaner_complete_take(tmp_path):
    script = "The doors open on Monday after the evening show."
    texts = ["The doors open on Monday.", script.replace("Monday", "Tuesday")]
    ctx = recording_ctx(tmp_path, texts, script=script)
    ctx.profile.values["retakes.script_pick"] = "best"
    doc = run(ctx)
    row = doc["script"]["lines"][0]
    a, b = row["attempts"]
    assert not a["complete"] and b["complete"] and a["score"] < b["score"]
    assert row["chosen"] == 0 and row["runner_up"] == 1 and f"{a['coverage']:.0%}" in row["why"]
    assert doc["flags"] == {"1": ["other_take"]}


def test_ordered_steps_are_not_corrections(tmp_path):
    texts = ["Repeat for step one with fresh paint.", "Repeat for step two with fresh paint."]
    doc = run(recording_ctx(tmp_path, texts))
    assert doc["flags"] == {} and "corrections" not in doc
    assert "step" in doc["protected"][0]["reasons"]


def test_script_negation_survives_a_modifier(tmp_path):
    script = "We will not charge you extra for delivery."
    texts = [script.replace("not", "not ever"), script.replace("not ", "")]
    doc = run(recording_ctx(tmp_path, texts, script=script))
    assert doc["script"]["lines"][0]["chosen"] == 0
    assert doc["flags"] == {"1": ["other_take"]}


def test_corrected_line_said_twice(tmp_path):
    texts = ["I paid $20 for the pair.", "I paid $25 for the pair.", "I paid $25 for the pair."]
    doc = run(recording_ctx(tmp_path, texts))
    assert doc["flags"] == {"0": ["retake"], "1": ["retake"]}
    assert doc["corrections"] == [{"sids": [0], "against": [1], "uncertain": True, "reasons": ["number"]}]
