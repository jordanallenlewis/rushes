"""The same caption requests go through every interpreter, with a real cut to lose."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rushes import conversation, directions, edit_log, feedback, review_pack, style_notes, thread
from rushes.agent import tools
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.serve import start

from .test_feedback import _synthetic_run
from .test_style_notes import _Model

TABLE = json.loads(Path(__file__).with_name("caption_requests.json").read_text())
REQUESTS = [p.format(n) for n in TABLE["names"] for p in TABLE["requests"]] + TABLE["extra"]
BIGGER = {"make the captions bigger", "the captions are too small"}


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    take, run, _ = _synthetic_run(tmp_path_factory.mktemp("spoken"))
    words = run / "work/words.json"
    doc = read_artifact(words, "words")
    doc[0]["w"] = "caption"
    write_artifact(words, "words", doc)
    write_artifact(run / "work/captions.json", "captions", {"chunks": 0, "lint": [], "cues": []})
    pack = review_pack.build(run, take=take)
    assert pack["cuts"][0]["words"][0]["text"] == "caption" and not pack["captions"]
    return run, pack, load("talking-head")


def only_captions(profile):
    assert not [k for k in profile if not k.startswith("captions.")]


@pytest.mark.parametrize("text", REQUESTS)
@pytest.mark.parametrize("door", ["notes", "studio", "thread", "conversation", "start", "style", "model", "mcp"])
def test_caption_boundary(door, text, tmp_path, recording, monkeypatch):
    assert len(set(REQUESTS)) >= 80
    source, pack, prof = recording
    note = {"t": 0.2, "text": text}
    if door == "start":
        # A stale client can pass either inference. Explicit controls are tested separately.
        start.save(tmp_path, {"about": text, "likely": ["length", "shape"], "length": 20, "shape": "upright"})
        start.apply(tmp_path, prof)
        assert start.view(tmp_path)["about"] == text
        only_captions(k.removeprefix("profile/") for k in edit_log.snapshot(tmp_path))
        return
    if door == "style":
        model = _Model({"rows": [{"n": 1, "key": "cut.max_pause", "value": 0.2}]})
        result = style_notes.propose(prof, text, model)
        only_captions(r["key"] for r in result["rows"] + result["unchanged"])
        if text in BIGGER:
            assert any(r["key"] == "captions.size" and r["proposed"] > r["current"] for r in result["rows"])
        return
    if door == "model":
        cut = {"id": pack["cuts"][0]["id"], "action": "reject"}
        model = _Model({"decisions": [cut], "profile": {"cut.max_pause": 0.2}})
        decisions, values, warnings = feedback.propose(model, pack, {"notes": [{**note, "near": []}]}, prof)
        assert not decisions and not values and warnings
        return
    if door == "notes":
        result = feedback.apply(pack, {"notes": [note]}, {}, base=prof.get)
        edits = result["edits"]
    else:
        monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
        take = tmp_path / "take"
        run = shutil.copytree(source, take / "_rushes" / prof.name)
        ctx = Ctx(take, run, prof)
        if door == "studio":
            parsed = directions.parse_to_run(ctx, prof, text, at=0.2, llm=True)
            edits = feedback.apply(pack, thread._merge({}, parsed, None), {}, base=prof.get)["edits"]
            if not parsed["changes"]:
                assert parsed.get("refused") and parsed["message"]
        else:
            pending = {"notes": [{"t": 0.2, "text": "delete this"}]}
            feedback.save(take, run, pending, prof)
            if door == "conversation":
                conversation.turn(ctx, "change", text, 0.2, None, None)
            elif door == "thread":
                thread.say(ctx, prof, text, at=0.2)
            else:
                args = {"take": take.name, "profile": prof.name, "text": text, "at": 0.2}
                reply = tools.call_tool("rushes_say", args, root=tmp_path)
                assert reply["ok"], reply
            file = take / "edits.json"
            edits = read_artifact(file, "edits") if file.exists() else {}
    assert not set(edits) - {"schema", "profile", "captions"}, edits
    only_captions(edits.get("profile", {}))
    if text in BIGGER:
        assert edits["profile"]["captions.size"] > prof.get("captions.size")


def test_non_caption_words_keep_their_meaning():
    from rushes import caption_scope

    for word in ("substation", "substitutes", "retitle", "subtleties", "capture"):
        assert caption_scope.accepts(word, "cut.fillers")


def test_spoken_caption_needs_an_explicit_word_request(recording):
    _, pack, _ = recording
    result = directions.parse('remove the spoken word "caption" at 0:01', pack)
    assert result["changes"][0]["decision"]["words"]["out"] == [pack["cuts"][0]["words"][0]["ref"]]


def test_refusal_leaves_the_pending_document_alone(tmp_path, recording):
    run, _, prof = recording
    ctx = Ctx(tmp_path, shutil.copytree(run, tmp_path / "run"), prof)
    feedback.save(tmp_path, ctx.outdir, {"notes": [{"t": 0.2, "text": "delete this"}]}, prof)
    path = tmp_path / "feedback.json"
    before = path.read_bytes()
    reply = thread.say(ctx, prof, "remove subtitles from 5 to 1", at=0.2)
    assert reply["reply"]["status"] == "unchanged" and not reply["next"]
    assert path.read_bytes() == before and not (tmp_path / "edits.json").exists()


def test_split_requires_a_separate_target(recording):
    _, pack, prof = recording
    result = directions.parse("cut this sentence and turn the subtitles off", pack, at=0.2)
    assert result["understood"]
    edits = feedback.apply(pack, thread._merge({}, result, None), {}, base=prof.get)["edits"]
    assert edits["cut"] == [0] and edits["profile"] == {"captions.subtitles": "off"}
    for text in ("turn the captions off and remove this", "delete this and the captions", "subtitles off and cut it"):
        result = directions.parse(text, pack, at=0.2)
        assert result.get("refused") and not result["changes"]


def test_style_scope_and_approval(recording):
    from rushes.contract import RushesError

    _, _, prof = recording
    assert not style_notes.propose(prof, "subtitles off?")["rows"]
    assert style_notes.propose(prof, "remove the ums from captions")["unmapped"]
    rows = style_notes.propose(prof, "remove repeated words from captions only")["rows"]
    assert [(r["key"], r["proposed"]) for r in rows] == [("captions.clean_repeats", True)]
    split = _Model({"rows": [{"n": 2, "key": "cut.max_pause", "value": 0.2}]})
    result = style_notes.propose(prof, "show subtitles between 10 and 20 seconds", split)
    assert not result["rows"] and result["warnings"]
    assert not style_notes.propose(prof, "captions only, remove the ums")["rows"]
    with pytest.raises(RushesError, match="caption"):
        style_notes.approved(prof, [{"phrase": "sub-titles", "key": "cut.fillers", "value": "remove"}])


def test_inferences_must_come_from_the_other_request(recording):
    _, _, prof = recording
    doc = {"length": 60, "shape": "upright", "about": "make it vertical and show captions from 10 to 20 seconds"}
    assert start.settings_of(doc, prof)["cut.target_s"] == 60
    doc["likely"] = ["shape", "length"]
    assert start.settings_of(doc, prof) == start.SHAPE_KEYS["upright"]
    doc["about"] = "A 60-second video with subtitles only for Shorts"
    settings = start.settings_of(doc, prof)
    assert settings["cut.target_s"] == 60 and "render.height" not in settings


def test_caption_request_leaves_the_existing_brief_and_edit_intact(tmp_path, recording):
    _, _, prof = recording
    start.save(tmp_path, {"about": "A 60 second video", "length": 60, "likely": ["length"]})
    start.apply(tmp_path, prof)
    before = edit_log.snapshot(tmp_path)
    assert before["profile/cut.target_s"] == 60
    start.save(tmp_path, {"about": "captions from 10 to 20 seconds", "length": 20, "likely": ["length"]})
    start.apply(tmp_path, prof)
    assert edit_log.snapshot(tmp_path) == before
