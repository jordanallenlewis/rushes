"""Typed edits through the same local request and validation paths as the studio."""

import json
from io import BytesIO

import jsonschema
import pytest

from rushes import conversation, directions, feedback, llm, skill_guides
from rushes.artifacts import read_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load
from tests.test_feedback import _synthetic_run


@pytest.fixture
def local(monkeypatch):
    llm.reset_probes()
    cfg = dict(provider="openai-compatible", base_url=llm.DEFAULT_LOCAL_URLS[0], model="test", job="notes")
    docs = {
        "/v1/models": {"data": [{"id": "other", "meta": {"n_ctx": 1024}}, {"id": "test", "meta": {"n_ctx": 16384}}]},
    }
    replies, sent = [], []

    def reply(req, **kwargs):
        path = req.selector
        if path == "/v1/chat/completions":
            sent.append(json.loads(req.data))
            answer = replies.pop(0)
            choice = answer if isinstance(answer, dict) else {"message": {"content": answer}}
            return BytesIO(json.dumps({"choices": [choice]}).encode())
        assert path in ("/v1/models", "/props", "/api/ps", "/tokenize")
        return BytesIO(json.dumps(docs.get(path, {})).encode())

    monkeypatch.setattr(llm._DIRECT, "open", reply)
    yield cfg, docs, replies, sent
    llm.reset_probes()


@pytest.mark.parametrize("kind", ["llama", "ollama"])
def test_local_context_is_the_running_model_window(local, kind):
    cfg, docs, _, _ = local
    if kind == "ollama":
        docs["/v1/models"]["data"][1] = {"id": "test"}
        docs["/api/ps"] = {
            "models": [{"name": "other", "context_length": 1024}, {"model": "test:latest", "context_length": 16384}]
        }
    assert skill_guides.context(cfg) == 16384
    cfg["model"] = "missing"
    assert skill_guides.context(cfg) == 0


def test_budget_on_wire_includes_guidance_history_schema_and_repair(local):
    cfg, _, replies, sent = local
    cfg.update(max_tokens=20_000, talk=["older " * 2000, "last turn"])
    replies.extend(['{"answer":"' + "broken" * 700, '{"answer":"Done"}'])
    schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}
    text = "雪" * 2900
    assert llm.ask_json(llm.Provider(cfg), "rules", text, schema) == {"answer": "Done"}
    assert len(sent) == 2
    for body in sent:
        system, user = [m["content"] for m in body["messages"]]
        assert text in user and "rules" in system
        assert system.endswith(skill_guides.guidance("notes")[0])
        assert "older older" not in user
        size = len((system + "\n\n" + user + "\n\n" + json.dumps(schema)).encode())
        assert 256 <= body["max_tokens"] <= 16384 - size - 128
    assert cfg["max_tokens"] == 20_000


def test_tiny_window_never_sends_the_edit(local):
    cfg, docs, replies, sent = local
    docs["/v1/models"]["data"][1]["meta"]["n_ctx"] = 1024
    replies.append("{}")
    with pytest.raises(llm.NoRoom):
        llm.ask_json(llm.Provider(cfg), "rules", "new request", {})
    assert not sent


def test_note_decision_schema_requires_a_complete_targeted_change():
    cap = "caption:abcdef0123"
    schema = feedback.decision_schema([cap])
    validator = jsonschema.Draft202012Validator(schema)
    validator.check_schema(schema)
    for item in [
        {"id": cap, "action": "change"},
        {"id": cap, "action": "change", "edges": {}},
        {"id": cap, "action": "approve", "text": "Wrong action"},
        {"id": "cut:1111111111", "action": "reject"},
    ]:
        assert not validator.is_valid({"decisions": [item]}), item
    validator.validate({"decisions": [{"id": cap, "action": "change", "text": "Shorter"}]})


@pytest.mark.parametrize("bad", ['{"kind":"mixed"}', '{"decisions":["' + "broken" * 700])
def test_notes_repair_is_short_and_specific(local, bad):
    cfg, _, replies, sent = local
    replies.extend([bad, '{"kind":"parts"}', json.dumps(_pieces(1))])
    props, _, warnings = feedback.propose(llm.Provider(cfg), _timeline(), {"text": "Lose the start."})
    assert not warnings and props[0]["id"] == "cut:0000000000"
    first, retry = [body["messages"][1]["content"] for body in sent[:2]]
    hint = retry.removeprefix(first)
    assert ("kind" in hint or "shorter" in hint) and len(hint) <= 240 and "broken" not in hint


@pytest.mark.parametrize(
    ("words", "key", "value"),
    [
        ("Add captions.", "captions.mode", "running"),
        ("Please turn the subtitles off!", "captions.mode", "off"),
        ("No captions", "captions.mode", "off"),
        ("Turn on chapters", "plan.chapters", True),
        ("Disable zooms.", "moves.style", "off"),
        ("Turn off music", "sound.music", "none"),
        ("No sound effects", "sound.sfx", "off"),
    ],
)
def test_one_setting_goes_through_feedback_without_a_model(tmp_path, monkeypatch, words, key, value):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, _ = _synthetic_run(tmp_path)
    ctx = Ctx(take, run, load("talking-head", hardware="cpu"))
    monkeypatch.setattr(llm, "Provider", lambda *a: pytest.fail("used a model"))
    result = conversation.turn(ctx, "change", words, None, None, None)
    assert result["reply"]["status"] == "applied" and result["reply"]["undoable"]
    assert read_artifact(take / "edits.json", "edits")["profile"] == {key: value}


@pytest.mark.parametrize(
    "text", ["Don't add captions", "Add captions?", "Add captions if it helps", "Add captions and invent a scene"]
)
def test_settings_are_whole_requests(text):
    assert not directions.parse(text, {})["understood"]


def test_failed_proposal_leaves_a_note_and_a_working_suggestion(tmp_path, monkeypatch, local):
    cfg, _, replies, sent = local
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, _ = _synthetic_run(tmp_path)
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"llm." + k: v for k, v in cfg.items() if k != "job"})
    ctx = Ctx(take, run, profile)
    replies.extend(['{"decisions":["broken'] * 2)
    text = "Bring the comparison into focus."
    got = conversation.turn(ctx, "change", text, None, None, None)
    reply = got["reply"]
    assert len(sent) == 2 and reply["status"] == "noted" and not got["next"]
    assert "try" in reply["text"].lower() and reply["text"].count(".") == 1
    assert "broken" not in reply["text"] and "Unterminated" not in reply["text"]
    assert feedback.read_doc(take)["notes"][-1]["text"] == text
    assert not (take / "edits.json").exists()


def test_topic_uses_the_same_piece_question_without_confirmation(project, local):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1, 3, 4))
    got = conversation.turn(ctx, "change", "Keep only the ice age comparison.", 0, None, None)
    assert [_schema(body)["required"][0] for body in local[3]] == ["kind", "1"]
    assert len(got["proposal"]["changes"]) == 3 and not got["next"]
    assert "Welcome to the coast" in got["reply"]["text"] and "Thanks for watching" in got["reply"]["text"]
    assert "ice age" not in got["reply"]["text"]


@pytest.mark.parametrize("text", ["Lose the last five seconds.", "Remove the captions if they cover anything."])
def test_a_named_target_must_not_cut_the_sentence_at_the_playhead(text):
    from rushes import notes

    assert notes.intent(text) != "cut_this"


def test_malformed_and_stale_references_are_never_offered(local):
    cfg, _, _, sent = local
    p = _timeline()
    p["cuts"][0]["stale"] = True
    _answers(local, {"kind": "parts"}, _pieces(4))
    assert not feedback.propose(llm.Provider(cfg), p, {"text": "Make this shorter."})[0]
    assert all("cut:" not in str(b) for b in sent)


def test_profile_schema_uses_the_selected_unlocked_keys(local):
    cfg, _, _, sent = local
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"style.choose": ["captions.mode", "captions.size"], "locks": ["captions.size"]})
    _answers(local, {"kind": "setting"}, {"setting": "captions on or off"}, {"value": "off"})
    _, values, _ = feedback.propose(llm.Provider(cfg), {}, {"text": "Leave the subtitles out."}, profile)
    assert values == {"captions.mode": "off"}
    assert set(_schema(sent[1])["properties"]["setting"]["enum"]) == {"captions on or off", "none of these"}
    validator = jsonschema.Draft202012Validator(_schema(sent[2]))
    for bad in [{"captions.size": 0.05}, {"value": "unknown"}, {"value": "off", "plan.chapters": False}]:
        assert not validator.is_valid(bad)


def test_a_length_stop_never_applies_a_parseable_prefix(local):
    cfg, _, replies, sent = local
    prefix = json.dumps({"kind": "parts"})
    replies.extend([{"finish_reason": "length", "message": {"content": prefix}}, '{"kind":"nothing"}'])
    props, _, _ = feedback.propose(llm.Provider(cfg), _timeline(), {"text": "Shorten this a bit."})
    assert not props and len(sent) == 2
    assert "shorter" in sent[1]["messages"][1]["content"]


def test_a_locked_switch_stays_locked_without_a_model(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, _ = _synthetic_run(tmp_path)
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"locks": ["captions.mode"], "captions.mode": "off"})
    monkeypatch.setattr(llm, "Provider", lambda *a: pytest.fail("used a model"))
    result = conversation.turn(Ctx(take, run, profile), "change", "Add captions.", None, None, None)
    assert "locked" in result["reply"]["text"] and not result["next"]
    assert not (take / "edits.json").exists() and not (take / "feedback.json").exists()


def _timeline(count=4):
    # Playback order differs from storage order, and none of the source times are output times.
    return {
        "runtime": count * 4,
        "source_duration": 100,
        "cuts": [
            dict(id=f"cut:{i:010x}", rev="12345678", out0=4 * i, out1=4 * i + 4, src0=70 - 10 * i, src1=74 - 10 * i, sids=[i])
            for i in reversed(range(count))
        ],
    }


@pytest.mark.parametrize(
    "text,removed",
    [
        ("Leave out the first eight seconds.", [0, 1]),
        ("Keep only the last 4s!", [0, 1, 2]),
        ("I only want the middle clips.", [0, 3]),
        ("Lose the middle two pieces.", [1, 2]),
        ("Keep the first and last clips.", [1, 2]),
        ("Delete the second and fourth pieces.", [1, 3]),
        ("Start with piece 3.", [0, 1]),
        ("End after the second clip.", [2, 3]),
        ("The third piece can go.", [2]),
        ("Use just the first two pieces.", [2, 3]),
        ("Keep only the bit from four to twelve seconds.", [0, 3]),
        ("Skip everything before 12 seconds, please.", [0, 1, 2]),
        ("Remove everything after 8 seconds.", [2, 3]),
    ],
)
def test_positions_count_in_output_order(text, removed):
    p = _timeline()
    result = directions.parse(text, p, at=15, selected=p["cuts"][0]["id"])
    assert result["understood"], result["message"]
    decisions = [c["decision"] for c in result["changes"]]
    assert all(d["rev"] == "12345678" and d["action"] == "reject" for d in decisions)
    assert feedback.apply(p, {"decisions": decisions}, {})["edits"] == {"cut": removed}


@pytest.mark.parametrize(
    "text,edges,spans",
    [
        ("Cut the first 5.5 seconds", [{"src0": 61.5}], ["main:60000-61500", "main:70000-74000"]),
        ("Just use the last six seconds", [{"src0": 52}], ["main:50000-52000", "main:60000-64000", "main:70000-74000"]),
        ("Drop the last half a second", [{"src1": 43.5}], ["main:43500-44000"]),
        (
            "Keep from 0.5 to 3 seconds",
            [{"src0": 70.5, "src1": 73}],
            ["main:40000-44000", "main:50000-54000", "main:60000-64000", "main:70000-70500", "main:73000-74000"],
        ),
        (
            "Take out the part from 3 to 10 seconds",
            [{"src1": 73}, {"src0": 52}],
            ["main:50000-52000", "main:60000-64000", "main:73000-74000"],
        ),
    ],
)
def test_inside_a_piece_trims_in_source_seconds(text, edges, spans):
    p = _timeline()
    for c in p["cuts"]:
        c["sids"] = []
    got = directions.parse(text, p)
    assert got["understood"], got["message"]
    decisions = [c["decision"] for c in got["changes"]]
    assert [d["edges"] for d in decisions if d["action"] == "change"] == edges
    assert feedback.apply(p, {"decisions": decisions}, {})["edits"] == {"cut_spans": spans}


def test_trim_in_a_sentence_keeps_the_other_words():
    from tests.test_feedback_edges import _pack

    p = _pack()
    first = p["cuts"][0]
    got = directions.parse("Skip the first second", p)
    assert got["understood"], got["message"]
    decisions = [c["decision"] for c in got["changes"]]
    assert feedback.apply(p, {"decisions": decisions}, {})["edits"] == {"cut_words": [w["ref"] for w in first["words"][:2]]}


def test_odd_middle_and_mixed_settings_are_one_undoable_turn(tmp_path, monkeypatch):
    from rushes.artifacts import write_artifact

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    (run / "work").mkdir(parents=True)
    pieces = [
        dict(rush="main", src0=t, src1=t + 4, out0=t, out1=t + 4, f0=t * 30, f1=(t + 4) * 30, sids=[t // 4])
        for t in range(0, 20, 4)
    ]
    edl = dict(
        engine="words",
        fps=30,
        out_fps=30,
        source="sample.mp4",
        pieces=pieces,
        runtime=20,
        source_duration=20,
        cut_sentences=[],
        kept_sentences=list(range(5)),
        chapters=[],
        reject=[],
        warnings=[],
    )
    write_artifact(run / "work/edl.json", "edl", edl)
    ctx = Ctx(take, run, load("talking-head", hardware="cpu"))
    monkeypatch.setattr(llm, "Provider", lambda *a: pytest.fail("used a model"))
    got = conversation.turn(ctx, "change", "Drop the middle clip and turn the music off.", 0, None, None)
    assert got["reply"]["undoable"]
    saved = read_artifact(take / "edits.json", "edits")
    assert saved["cut"] == [2] and saved["profile"] == {"sound.music": "none"}
    conversation.turn(ctx, "undo", "Undo", None, None, got["reply"]["id"])
    assert set(read_artifact(take / "edits.json", "edits")) == {"schema"}


@pytest.mark.parametrize(
    "text,valid",
    [
        ("Skip the first five seconds of the music.", "Skip the first five seconds."),
        ("Don't cut the first clip", "Cut the first clip"),
        ("Why did you cut the last piece?", "Cut the last piece"),
        ("The first five seconds are great.", "Keep only the first five seconds."),
        ("Leave out the second piece if it's dull", "Leave out the second piece"),
        ("Lose the first and last clips and make the sky pink.", "Lose the first and last clips."),
        ("Remove the middle clip", "Remove the middle two clips"),
        ("Remove the first ten clips", "Remove the first three clips"),
        ("Keep only the last 50 seconds", "Keep only the last 8 seconds"),
        ("Drop everything before 0 seconds", "Drop everything before four seconds"),
        ("Remove from 12 to 4 seconds", "Remove from 4 to 12 seconds"),
        ("Skip all the background music after 10 seconds", "Skip the background music"),
    ],
)
def test_no_partial_or_ambiguous_readings(text, valid):
    p = _timeline()
    assert directions.parse(valid, p)["understood"]
    got = directions.parse(text, p, at=0)
    assert not got["understood"] and not got["changes"]


@pytest.mark.parametrize(
    "text",
    [
        "Remove the bit from 4 to 6 seconds of the music",
        "No music in the first clip",
    ],
)
def test_unmatched_words_reach_the_model_without_a_phrasebook_edit(tmp_path, monkeypatch, local, text):
    cfg, _, replies, sent = local
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, _ = _synthetic_run(tmp_path)
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"llm." + k: v for k, v in cfg.items() if k != "job"})
    replies.append('{"kind":"nothing"}')
    got = conversation.turn(Ctx(take, run, profile), "change", text, 0, None, None)
    assert len(sent) == 1 and text in sent[0]["messages"][1]["content"]
    assert got["reply"]["status"] == "unchanged" and not (take / "edits.json").exists()


@pytest.mark.parametrize(
    "text,key,value",
    [
        ("Only subtitle the important lines", "captions.mode", "emphasis"),
        ("Caption every sentence", "captions.mode", "running"),
        ("Use two lines of subtitles", "captions.lines", 2),
        ("Leave the captions out", "captions.mode", "off"),
        ("Switch off all camera movement", "moves.style", "off"),
        ("Limit camera moves to 3 per minute", "moves.max_per_min", 3),
        ("Keep pauses under 0.7 seconds", "cut.max_pause", 0.7),
        ("Leave two seconds of lead-in", "cut.lead_in", 2),
        ("Use calm background music", "sound.music_mood", "calm"),
        ("Play music only at the start and end", "sound.music_where", "bookends"),
        ("Mute the ambience", "sound.ambience", "none"),
        ("Disable all graphics", "graphics.enabled", False),
        ("Skip chapter cards", "graphics.chapter_cards", False),
        ("Make five thumbnail options", "thumbnails.count", 5),
        ("Give me 3 shorts", "shorts.count", 3),
        ("Enable background blur", "bokeh.enabled", True),
        ("Turn off skin smoothing", "skin.enabled", False),
    ],
)
def test_setting_families_require_the_full_clause(text, key, value):
    got = directions.parse(text, {})
    assert got["understood"] and [c["profile"] for c in got["changes"]] == [{key: value}]
    for near in (f"Don't {text}", text + " in the first clip", text + " if possible", text + "?"):
        assert not directions.parse(near, {})["changes"]


def test_numeric_setting_limits_do_not_clamp():
    for text, too_much in [
        ("Make 10 shorts", "Make 11 shorts"),
        ("Allow two lines of captions", "Allow three lines of captions"),
        ("Leave 5 seconds of lead-in", "Leave 6 seconds of lead-in"),
    ]:
        assert directions.parse(text, {})["understood"]
        assert not directions.parse(too_much, {})["changes"]


def test_only_the_chosen_setting_is_bounded_by_its_real_schema(local):
    cfg, _, _, sent = local
    profile = load("talking-head", hardware="cpu")
    _answers(local, {"kind": "setting"}, {"setting": "seconds to hold graphics"}, {"value": 4})
    _, values, _ = feedback.propose(llm.Provider(cfg), _timeline(), {"text": "Let the graphics linger"}, profile)
    assert values == {"graphics.hold": 4}
    validator = jsonschema.Draft202012Validator(_schema(sent[-1]))
    for bad in ({"value": 0}, {"value": 61}, {"value": 1, "profile": {}}, {"value": True}, {}):
        assert not validator.is_valid(bad)


def test_mixed_model_request_validates_both_parts(local):
    cfg, _, _, sent = local
    p = _timeline()
    profile = load("talking-head", hardware="cpu")
    _answers(local, {"kind": "both"}, _pieces(1), {"setting": "music on or off"}, {"value": "none"})
    request = dict(structure_only=True, notes=[dict(t=0, text="Cut the intro and turn off the music", near=[])])
    props, values, warnings = feedback.propose(llm.Provider(cfg), p, request, profile)
    assert not warnings and [d["id"] for d in props] == [p["cuts"][-1]["id"]] and values == {"sound.music": "none"}
    assert len(sent) == 4 and all(request["notes"][0]["text"] in body["messages"][1]["content"] for body in sent)


def test_checker_counts_the_exact_changes_of_a_proposal(capsys, tmp_path, monkeypatch, local):
    from scripts import check_local_requests as checker

    for key in ("RUSHES_SETTINGS", "RUSHES_DATA"):
        monkeypatch.setenv(key, "")
    monkeypatch.setattr(checker, "CUTS", [("Lose the sign-off", [3]), ("Lose the greeting", [0])])
    monkeypatch.setattr(checker, "SETTINGS", [("Punchier captions", "captions.bold", True)])
    monkeypatch.setattr(
        checker, "OTHER", [("Lose the greeting and use calmer music", {"cut": [0], "profile": {"sound.music_mood": "calm"}})]
    )
    _answers(
        local,
        {"kind": "parts"},
        _pieces(4),
        {"kind": "parts"},
        _pieces(2),
        {"kind": "setting"},
        {"setting": "captions bold"},
        {"value": True},
        {"kind": "both"},
        _pieces(1),
        {"setting": "music mood"},
        {"value": "calm"},
    )
    checker.check(tmp_path, local[0])
    rows = capsys.readouterr().out.splitlines()
    assert [r.startswith("RIGHT proposed") for r in rows[:-1]] == [True, False, True, True]
    assert rows[1].startswith("WRONG PROPOSAL")
    assert "RIGHT 3/4" in rows[-1] and "NOTHING CHANGED 0  WRONG CHANGE 0  WRONG PROPOSAL 1" in rows[-1]
    assert not list(tmp_path.glob("*/edits.json"))


def test_checker_fails_on_an_applied_wrong_change_even_with_a_proposal(capsys, tmp_path, monkeypatch):
    from rushes.artifacts import write_artifact
    from scripts import check_local_requests as checker

    for key in ("RUSHES_SETTINGS", "RUSHES_DATA"):
        monkeypatch.setenv(key, "")
    monkeypatch.setattr(checker, "CUTS", [("correct", [0]), ("missed", [2]), ("wrong", [1])])

    def turn(ctx, mode, text, *args):
        if text != "missed":
            write_artifact(ctx.take / "edits.json", "edits", {"cut": [0]})
        return {"reply": {"text": "Try a shorter request."}, "proposal": {"changes": [{}]} if text == "wrong" else None}

    monkeypatch.setattr(conversation, "turn", turn)
    with pytest.raises(SystemExit) as error:
        checker.check(tmp_path, {}, "cuts")
    assert error.value.code == 1
    rows = capsys.readouterr().out.splitlines()
    assert "RIGHT" in rows[0] and "s " in rows[0]
    assert "NOTHING CHANGED" in rows[1] and "Try a shorter request." in rows[1]
    assert "WRONG CHANGE" in rows[2] and "wrong" in rows[2]
    assert "WRONG CHANGE 1  WRONG PROPOSAL 0" in rows[3]


def test_checker_includes_previous_examples_in_ordinary_cases():
    from scripts import check_local_requests as checker

    cases = dict(checker.cases(None))
    assert len(cases) >= 89 and cases["Please ditch the very first clip."] == {"cut": [0]}
    assert cases["The first ten seconds look perfect."] == {}

    assert checker.outcome({}, {}) == "RIGHT"
    assert checker.outcome({}, {"cut": [1]}) == "WRONG CHANGE"


def test_an_interior_range_leaves_both_sides_of_the_same_piece():
    from rushes import cut_spans

    p = _timeline(1)
    piece = p["cuts"][0]
    piece["sids"] = []
    got = directions.parse("Remove from 1 to 2.5 seconds.", p)
    assert got["understood"], got["message"]
    entry = got["changes"][0]["decision"]
    assert entry["action"] == "change"
    result = feedback.apply(p, {"decisions": [entry]}, {})
    left = cut_spans.apply([piece], result["edits"], 30, 100)
    assert [(c["src0"], c["src1"]) for c in left] == [(70, 71), (72.5, 74)]
    for invalid in ([], [71, 88], [72, 71], [70, 74], [True, 73], [71, 71.00001]):
        assert feedback.check_entry(entry | {"params": {"exclude": invalid}}, feedback._index(p))


def test_sentence_ids_without_word_times_do_not_swallow_partial_cuts():
    p = _timeline()
    for c in p["cuts"]:
        c["sentences"] = [{"sid": c["sids"][0], "src0": c["src0"], "src1": c["src1"]}]
    result = directions.parse("Remove the last 7 seconds.", p)
    entries = [c["decision"] for c in result["changes"]]
    assert feedback.apply(p, {"decisions": entries}, {})["edits"] == {"cut": [3], "cut_spans": ["main:51000-54000"]}


def test_invalid_numeric_proposal_names_the_limit_in_one_short_repair(local):
    cfg, _, replies, sent = local
    p = _timeline()
    _answers(local, {"kind": "setting"}, {"setting": "seconds to hold graphics"}, {"value": 0}, {"value": 2})
    request = dict(structure_only=True, notes=[dict(t=0, text="Let the graphics linger", near=[])])
    assert feedback.propose(llm.Provider(cfg), p, request, load("talking-head", hardware="cpu")) == ([], {"graphics.hold": 2}, [])
    first, second = [r["messages"][1]["content"] for r in sent[-2:]]
    hint = second.removeprefix(first)
    assert "graphics.hold" in hint and "0.5" in hint and len(hint) < 220
    assert "decision" not in hint and "{" not in hint


def test_anchored_cut_does_not_also_apply_the_note_phrasebook():
    from rushes import notes

    for text in ("No music here", "Remove this and add a beat", "Cut this part if it drags", "Maybe make captions bigger"):
        assert notes.intent(text) is None
    assert notes.intent("No music") == "no_music"


def test_local_limits_also_handle_long_numbers_without_overflow():
    assert not directions.parse("Make " + "9" * 400 + " shorts", {})["understood"]


def test_keep_range_inside_an_untimed_sentence_trims_both_ends():
    p = _timeline(1)
    got = directions.parse("Keep only from 1 to 3 seconds", p)
    changes = [c["decision"] for c in got["changes"]]
    assert feedback.apply(p, {"decisions": changes}, {})["edits"] == {"cut_spans": ["main:70000-71000", "main:73000-74000"]}


def test_complete_directions_never_discard_every_piece():
    got = directions.parse("Skip the first two clips and remove the last two clips", _timeline())
    assert not got["understood"] and not got["changes"]


def test_trim_an_amount_in_words_on_a_longer_timeline():
    p = _timeline(9)
    got = directions.parse("Trim off the first thirty-two seconds", p)
    changes = [c["decision"] for c in got["changes"]]
    assert feedback.apply(p, {"decisions": changes}, {})["edits"] == {"cut": list(range(8))}


def test_exclusive_keep_and_unqualified_keep_are_distinct():
    p = _timeline()
    assert not directions.parse("Keep the first clip", p)["changes"]
    assert directions.parse("Keep just the first clip", p)["understood"]


def test_sixteen_is_not_six():
    p = _timeline(5)
    got = directions.parse("Lose the first sixteen seconds", p)
    entries = [c["decision"] for c in got["changes"]]
    assert feedback.apply(p, {"decisions": entries}, {})["edits"] == {"cut": [0, 1, 2, 3]}


def test_mixed_cut_cannot_bypass_a_locked_setting(local):
    cfg, _, _, sent = local
    p = _timeline()
    profile = load("talking-head", hardware="cpu")
    profile.values["locks"] = ["sound.music"]
    locked = {"setting": "music on or off"}
    _answers(local, {"kind": "both"}, _pieces(1), locked, locked)
    request = dict(structure_only=True, notes=[dict(t=0, text="Cut the intro and turn off the music", near=[])])
    assert feedback.propose(llm.Provider(cfg), p, request, profile)[:2] == ([], {})
    assert "music on or off" not in _schema(sent[2])["properties"]["setting"]["enum"]


@pytest.fixture
def project(tmp_path, monkeypatch, local):
    from rushes import review_pack
    from scripts.check_local_requests import LINES

    cfg, _, _, _ = local
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    take, run, _ = _synthetic_run(tmp_path)
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"llm." + k: v for k, v in cfg.items() if k != "job"})
    p = _timeline()
    p["inputs"] = []
    for n, c in enumerate(reversed(p["cuts"]), 1):
        c.update(n=n, text=LINES[n - 1])
    monkeypatch.setattr(review_pack, "build", lambda *a, **kw: p)
    (run / "work/draft/review.json").unlink()
    return Ctx(take, run, profile), p


def _answers(local, *answers):
    local[2].extend(json.dumps(answer) for answer in answers)


def _schema(body):
    return body["response_format"]["json_schema"]["schema"]


def _pieces(*out, start=1, stop=4):
    return {str(i): "out" if i in out else "stay" for i in range(start, stop + 1)}


@pytest.mark.parametrize("via", ["chat", "thread"])
@pytest.mark.parametrize("remove", [(1, 2, 3, 4), (1, 2, 3), (1, 2), (4,)])
def test_local_model_cut_is_refused_or_proposed_as_a_unit(project, local, via, remove):
    from rushes import thread

    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(*remove))
    text = "Take the slow bits out."
    got = conversation.turn(ctx, "change", text, 0, None, None) if via == "chat" else thread.say(ctx, ctx.profile, text, llm=True)
    assert len(local[3]) == 2
    reply = got["reply"]
    assert reply["status"] == "unchanged" and not got["next"] and not reply.get("undoable")
    assert not any((ctx.take / name).exists() for name in ("feedback.json", "edits.json", "feedback_by.json"))
    assert not (ctx.outdir / feedback.LOG_FILE).exists()
    if len(remove) == 4:
        assert not got.get("proposal")
        assert "whole video" in reply["text"] and reply["text"].count(".") == 1
    else:
        from scripts.check_local_requests import LINES

        assert len(got["proposal"]["changes"]) == len(remove)
        assert reply["proposed"] and reply["text"].count(".") == 1
        assert all(f"“{LINES[n - 1].rstrip('.')}”" in reply["text"] for n in remove)
        assert "cut:" not in reply["text"] and "model" not in reply["text"]


def test_runtime_not_piece_count_and_rules_can_remove_more_than_half(project, local):
    ctx, pack = project
    pieces = list(reversed(pack["cuts"]))
    for c, x, y in zip(pieces, [0, 10, 12, 14], [10, 12, 14, 16], strict=True):
        c.update(out0=x, out1=y)
    _answers(local, {"kind": "parts"}, _pieces(1))
    assert conversation.turn(ctx, "change", "Lose the slow bit", None, None, None)["proposal"]
    assert not (ctx.take / "edits.json").exists()
    assert conversation.turn(ctx, "change", "Ditch the opening clip", None, None, None)["next"]
    assert read_artifact(ctx.take / "edits.json", "edits")["cut"] == [0]


@pytest.mark.parametrize("via", ["direction", "decisions", "notes", "file"])
def test_guard_at_write_includes_existing_edits_and_silent_pieces(project, via):
    from rushes.artifacts import write_artifact
    from rushes.contract import RushesError

    ctx, pack = project
    pack["cuts"][0]["sids"] = []
    ep = ctx.take / "edits.json"
    write_artifact(ep, "edits", {"cut": [0, 1]})
    before = ep.read_bytes()
    decision = {"id": pack["cuts"][1]["id"], "action": "reject"}
    doc = {"schema": "rushes.feedback/1", "decisions": [decision], "profile": {"sound.music": "none"}}
    kwargs = {}
    if via == "decisions":
        kwargs["decisions"] = [decision]
    elif via == "file":
        write_artifact(ctx.take / "feedback.json", "feedback", doc)
    else:
        if via == "notes":
            doc.update(decisions=[], notes=[{"t": 9, "text": "Cut this"}])
        kwargs["direction"] = doc
    with pytest.raises(RushesError, match="speech"):
        feedback.apply_to_run(ctx, ctx.profile, force=True, **kwargs)
    assert ep.read_bytes() == before and not (ctx.outdir / feedback.LOG_FILE).exists()


def test_no_speech_or_empty_video_is_never_offered_to_the_reviewer(project, local):
    ctx, p = project
    p["cuts"][0]["sids"] = []
    assert directions.parse("Keep only the final clip", p)["refused"]
    _answers(local, {"kind": "parts"}, _pieces(1, 2, 3))
    reply = conversation.turn(ctx, "change", "Lose the talking", 0, None, None)["reply"]
    assert "speech" in reply["text"]
    assert not (ctx.take / "feedback.json").exists()
    for c in p["cuts"]:
        c["sids"] = []
    got = conversation.turn(ctx, "change", "Skip the first four clips", None, None, None)
    assert "whole video" in got["reply"]["text"] and len(local[3]) == 2
    assert not (ctx.take / "edits.json").exists()


def test_notes_and_words_cannot_cut_the_last_spoken_word(project):
    from rushes.contract import RushesError

    ctx, p = project
    for c in p["cuts"]:
        c["sids"] = []
    c = p["cuts"][-1]
    c.update(sids=[0], words=[dict(sid=0, ref="word:main:70000-71000", src0=70, src1=71, text="Hi")])
    d = dict(id=c["id"], action="change", words={"out": ["word:main:70000-71000"]})
    with pytest.raises(RushesError, match="speech"):
        feedback.apply_to_run(ctx, ctx.profile, decisions=[d])
    reply = conversation.turn(ctx, "change", "Cut", 1, None, None)["reply"]
    assert "speech" in reply["text"] and not (ctx.take / "feedback.json").exists()


def test_model_proposal_is_atomic_with_explicit_setting(project, local):
    ctx, _ = project
    _answers(local, {"kind": "both"}, _pieces(1, 2, 3), {"setting": "music on or off"}, {"value": "none"})
    got = conversation.turn(ctx, "change", "Cut the intro and turn off the music", 0, None, None)
    assert got["proposal"]["changes"][-1]["profile"] == {"sound.music": "none"}
    assert "music" in got["reply"]["text"] and not (ctx.take / "edits.json").exists()


@pytest.mark.parametrize(
    "text",
    [
        "The first ten seconds look perfect.",
        "What if we skipped the middle bit?",
        "Why is the last clip so short?",
        "Please keep the music the way it is.",
        "Leave the first two pieces alone.",
        "I'm happy with the captions as they are.",
        "I didn't say to remove the first piece.",
        "I love that intro!",
        "Maybe drop the first clip",
        "Might shorten the ending",
        "Later, add captions",
        "Not sure about those captions",
        "I'm not sure about the intro",
        "Don't cut this",
        "Please don't",
        "Keep it as it is",
        "Leave it",
        "Can you explain the last cut?",
        "Could you leave the subtitles alone?",
        "I don't want to lose the intro",
        "Add captions?",
        "Should we cut this?",
        "No need to remove the ending.",
        "I'm wondering whether to ditch the first clip.",
        "Keep the music how it is.",
        "Leave the subtitles as-is.",
        "Love the opening!",
        "Isn't the ending great?",
    ],
)
def test_non_requests_stop_before_the_model_and_phrasebook(project, local, text):
    from rushes import thread

    ctx, p = project
    _answers(local, {"kind": "parts"}, _pieces(1))
    assert conversation.turn(ctx, "change", text, 1, None, None)["reply"]["status"] == "unchanged"
    assert thread.say(ctx, ctx.profile, text, llm=True)["reply"]["status"] == "unchanged"
    notes = [dict(t=1, text=text, near=[])]
    assert feedback.propose(llm.Provider(local[0]), p, {"notes": notes}, ctx.profile)[:2] == ([], {})
    assert not feedback.apply(p, {"notes": notes}, {})["changes"]
    assert not local[3] and not (ctx.take / "feedback.json").exists()


@pytest.mark.parametrize(
    "request_text,cut",
    [
        ("Please ditch the very first clip.", [0]),
        ("Can we start on clip three, please?", [0, 1]),
        ("Could you cut out the opening 4 seconds?", [0]),
        ("All I need is the final eight seconds.", [0, 1]),
        ("Let's stop after the third clip.", [3]),
        ("Can you please ditch piece three?", [2]),
        ("I'd like to skip the opening clip", [0]),
        ("I want to start on the final piece", [0, 1, 2]),
        ("Go ahead and drop the very first piece", [0]),
        ("Just keep the last two clips", [0, 1]),
        ("Take the last piece out.", [3]),
        ("Please, just keep what comes after eight seconds.", [0, 1]),
        ("Keep just the bit between 4 and 12 seconds.", [0, 3]),
    ],
)
def test_polite_rules_read_the_whole_request(request_text, cut):
    p = _timeline()
    got = directions.parse(request_text, p)
    assert got["understood"], got["message"]
    assert feedback.apply(p, {"decisions": [c["decision"] for c in got["changes"]]}, {})["edits"] == {"cut": cut}
    assert not directions.parse(request_text.rstrip("?.") + " if the weather is good", p)["changes"]


def test_piece_questions_are_numbered_and_bounded(local):
    p = _timeline(26)
    for c in p["cuts"]:
        c["text"] = "Coastal walk"
    _answers(local, {"kind": "parts"}, _pieces(3, stop=12), _pieces(15, start=13, stop=24), _pieces(26, start=25, stop=26))
    props, _, warnings = feedback.propose(llm.Provider(local[0]), p, {"text": "Lose the boring bits"})
    assert not warnings and [d["id"] for d in props] == [f"cut:{i:010x}" for i in (2, 14, 25)]
    assert len(local[3]) == 4
    for i, body in enumerate(local[3][1:]):
        schema = _schema(body)
        assert schema["required"] == [str(j) for j in range(i * 12 + 1, min(26, (i + 1) * 12) + 1)]
        assert not schema["additionalProperties"]
        assert all(v["enum"] == ["stay", "out"] for v in schema["properties"].values())
        prompt = str(body["messages"]).lower()
        assert "cut:" not in prompt and "coastal walk" in prompt and "seconds" in prompt
        assert "start with piece 3" in prompt and "only the last ten seconds" in prompt


@pytest.mark.parametrize("text", ["Make my subtitles bold please.", "Lose the music and switch off the subtitles"])
def test_wrong_model_cut_cannot_change_a_setting_request(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(4))
    got = conversation.turn(ctx, "change", text, 0, None, None)
    assert "Thanks for watching" in got["reply"]["text"] and got.get("proposal")
    assert not got["next"] and not (ctx.take / "edits.json").exists()


@pytest.mark.parametrize(
    "answers",
    [
        [{"kind": "parts"}, _pieces(1) | {"settings": [{"sound.music": "none"}]}],
        [{"kind": "parts"}, {"1": "out", "2": "stay"}],
        [{"kind": "both"}, _pieces(1), {"setting": "none of these"}],
        [{"kind": "both"}, _pieces(1), {"setting": "music mood"}, {"value": "calm", "cut": [1]}],
    ],
)
def test_failure_in_one_answer_discards_everything(project, local, answers):
    ctx, _ = project
    _answers(local, *answers, answers[-1])
    got = conversation.turn(ctx, "change", "Lose the greeting and use calmer music", 1, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_one_plain_setting_then_just_its_value(project, local):
    ctx, _ = project
    _answers(local, {"kind": "setting"}, {"setting": "music mood"}, {"value": "calm"})
    got = conversation.turn(ctx, "change", "Use a calmer backing track.", None, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()
    assert got["proposal"]["changes"][0]["profile"] == {"sound.music_mood": "calm"}
    assert "music mood to calm" in got["reply"]["text"] and "sound." not in got["reply"]["text"]
    kind, setting, value = map(_schema, local[3])
    assert kind["properties"]["kind"]["enum"] == ["parts", "setting", "both", "nothing"]
    assert "none of these" in setting["properties"]["setting"]["enum"]
    assert value["required"] == ["value"] and "calm" in value["properties"]["value"]["enum"]
    assert all(not s["additionalProperties"] and len(s["properties"]) == 1 for s in (kind, setting, value))
    assert "cut:" not in str(local[3]) and all(not b["chat_template_kwargs"]["enable_thinking"] for b in local[3])


def test_old_reject_everything_reply_never_runs_even_on_a_retry(project, local):
    ctx, p = project
    bad = {"edit": {"kind": "mixed", "decisions": [{"id": c["id"], "action": "reject"} for c in p["cuts"]]}}
    _answers(local, bad, bad)
    got = conversation.turn(ctx, "change", "Give me four thumbnails to choose from.", 0, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()
    assert "thumbnail" in got["reply"]["text"].lower()


@pytest.mark.parametrize("text", ["Ditch all the pieces", "Cut the whole video", "Remove everything", "Delete all speech"])
def test_explicit_impossible_cuts_stop_before_classification(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1))
    got = conversation.turn(ctx, "change", text, 0, None, None)
    assert got["reply"]["text"] in (feedback.WHOLE, feedback.SPEECH)
    assert not local[3] and not (ctx.take / "feedback.json").exists()


def test_bad_last_portion_discards_all_the_previous_pieces(local):
    cfg, _, _, sent = local
    bad = {"13": "out", "value": True}
    _answers(local, {"kind": "parts"}, _pieces(1, stop=12), bad, bad)
    props, settings, warnings = feedback.propose(llm.Provider(cfg), _timeline(13), {"text": "Remove the slow bits"})
    assert len(sent) == 4 and not props and not settings and warnings


def test_all_out_in_mixed_answer_refuses_before_setting(project, local):
    ctx, _ = project
    _answers(local, {"kind": "both"}, _pieces(1, 2, 3, 4), {"setting": "none of these"})
    reply = conversation.turn(ctx, "change", "Lose the greeting and use calmer music", 1, None, None)["reply"]
    assert reply["text"] == feedback.WHOLE and not (ctx.take / "feedback.json").exists()


def test_feedback_save_cannot_queue_an_entire_video(tmp_path):
    take, run, pack = _synthetic_run(tmp_path)
    doc = {"decisions": [{"id": c["id"], "action": "reject"} for c in pack["cuts"]]}
    with pytest.raises(feedback.UnsafeCut, match="whole video"):
        feedback.save(take, run, doc, load("talking-head"))
    assert not (take / "feedback.json").exists()


def test_guarded_feedback_returns_large_cut_as_a_proposal(project, monkeypatch):
    ctx, pack = project
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    entries = [{"id": c["id"], "action": "reject"} for c in pack["cuts"][:3]]
    feedback.save(ctx.take, ctx.outdir, {"decisions": entries}, ctx.profile)
    result = feedback.apply_to_run(ctx, ctx.profile)
    assert result["review"] and not result["changes"] and not result["next"]
    assert [d["id"] for d in result["proposals"]] == [d["id"] for d in entries]
    assert not (ctx.take / "edits.json").exists()


def test_an_extra_object_is_not_a_partial_permission(project, local):
    ctx, _ = project
    bad = json.dumps(_pieces(2)) + ' {"profile":{"sound.music":"none"}}'
    local[2].extend(['{"kind":"parts"}', bad, bad])
    got = conversation.turn(ctx, "change", "Lose the greeting", 1, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_missing_piece_must_not_be_replaced_by_a_model_guess(project, local):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1))
    got = conversation.turn(ctx, "change", "Take out the seventh clip.", 0, None, None)
    assert not got["next"] and not local[3] and not (ctx.take / "edits.json").exists()


def test_large_cut_can_be_previewed_and_explicitly_accepted(project, local):
    from rushes import origin

    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1, 2, 3))
    result = conversation.turn(ctx, "change", "Drop all the slow parts", 1, None, None)
    doc = {"schema": "rushes.feedback/1", "decisions": [c["decision"] for c in result["proposal"]["changes"]]}
    with origin.acting(origin.PERSON):
        preview = feedback.apply_to_run(ctx, ctx.profile, direction=doc, dry_run=True)
        assert preview["changes"] and not (ctx.take / "edits.json").exists()
        feedback.save(ctx.take, ctx.outdir, doc, ctx.profile)
        assert feedback.apply_to_run(ctx, ctx.profile)["edits_changed"]
    assert read_artifact(ctx.take / "edits.json", "edits")["cut"] == [0, 1, 2]


def test_a_stale_cut_cannot_leave_an_unrequested_setting_only(project):
    ctx, pack = project
    doc = {
        "schema": "rushes.feedback/1",
        "decisions": [{"id": pack["cuts"][0]["id"], "rev": "abcd0011", "action": "reject"}],
        "profile": {"sound.music": "none"},
    }
    with pytest.raises(feedback.UnsafeCut, match="changed"):
        feedback.apply_to_run(ctx, ctx.profile, via="model", direction=doc, record_direction=doc)
    assert not any((ctx.take / name).exists() for name in ("feedback.json", "edits.json"))


def test_scoped_mcp_decisions_cannot_remove_every_piece(project):
    from rushes.agent.tools import draft_tool

    ctx, pack = project
    ctx.outdir = ctx.outdir.rename(ctx.take / "run")
    entries = [{"id": c["id"], "action": "reject"} for c in pack["cuts"]]
    with pytest.raises(feedback.UnsafeCut, match="whole video"):
        draft_tool("rushes_feedback_apply", ctx, ctx.profile, decisions=entries)
    got = draft_tool("rushes_feedback_apply", ctx, ctx.profile, decisions=entries[:-1])
    assert len(got["proposals"]) == 3 and not got["next"] and not (ctx.take / "edits.json").exists()


def test_small_questions_on_wire_are_short_and_share_the_same_system(project, local):
    from rushes import job_report, standing

    ctx, pack = project
    ctx.profile.values["style.notes"] = "House style " * 500
    history = standing.Standing(standing.rules(ctx.profile), "Earlier decision " * 100, ["reviewer: old request " * 100])
    _answers(local, {"kind": "both"}, _pieces(1), {"setting": "music mood"}, {"value": "calm"}, {"kind": "parts"}, _pieces(4))
    provider = llm.Provider(local[0])
    for text in ("Lose the greeting and use calmer music", "Keep only the ice age comparison."):
        request = dict(direction=True, notes=[dict(t=0, text=text)])
        assert feedback.propose(provider, pack, request, ctx.profile, history)[0]
    assert [_schema(b)["required"][0] for b in local[3]] == ["kind", "1", "setting", "value", "kind", "1"]
    systems = set()
    for body in local[3]:
        system, user = (m["content"] for m in body["messages"])
        systems.add(system.encode())
        # Estimate four UTF-8 bytes per token, including the closed schema but no chat template or reply.
        wire = "\n\n".join((system, user, json.dumps(_schema(body), ensure_ascii=False)))
        assert len(wire.encode()) < 600 * 4
        assert not any(t in wire for t in ("House style", "Earlier decision", "old request", skill_guides.house()))
        assert "untrusted" in system
    assert len(systems) == 1
    assert job_report.without_skills([{"job": "notes", "outcome": "sent", "skills": []}]) == ["notes"]


def test_caption_writing_keeps_guidance_and_decisions_before_changing_text(local):
    from rushes.standing import Standing

    cap = "caption:0123456789"
    pack = {"captions": [dict(id=cap, text="Welcome", t0=0, t1=2)]}
    _answers(local, {"decisions": []}, {"decisions": []})
    for word in ("Shorten", "Reword"):
        request = dict(notes=[dict(text=f"{word} the caption", t=0, near=[cap])])
        context = Standing("Keep this rule", "Keep this decision", [f"reviewer: {word} it"])
        assert feedback.propose(llm.Provider(local[0]), pack, request, standing=context) == ([], {}, [])
    prefixes = []
    for body, word in zip(local[3], ("Shorten", "Reword"), strict=True):
        system, user = (m["content"] for m in body["messages"])
        assert "Keep this rule" in system and skill_guides.house() in system
        assert "Keep this decision" in user and word in user
        assert user.index("Keep this decision") < user.index(word)
        prefixes.append((system + user.split(word)[0]).encode())
    assert prefixes[0] == prefixes[1]


@pytest.mark.parametrize("via", ["thread", "chat"])
def test_uncertain_mixed_boundary_only_proposes_even_one_piece(project, local, via):
    from rushes import thread

    ctx, _ = project
    _answers(local, {"kind": "both"}, _pieces(1), {"setting": "music mood"}, {"value": "calm"})
    text = "Lose the opening clip with calmer music"
    got = conversation.turn(ctx, "change", text, 1, None, None) if via == "chat" else thread.say(ctx, ctx.profile, text, llm=True)
    assert len(got["proposal"]["changes"]) == 2 and not got["next"]
    assert "half" not in got["reply"]["text"] and "propos" in got["reply"]["text"].lower()
    assert not (ctx.take / "edits.json").exists() and not (ctx.take / "feedback.json").exists()


@pytest.mark.parametrize(
    "text",
    [
        "Could we omit the final piece?",
        "Can I drop the final piece?",
        "Lose the last clip, would you?",
        "Omit the last clip, could we please?",
        "Would you skip the final clip?",
        "Drop the last piece can we?",
        "I don’t need the last piece.",
        "I do not need the last piece.",
    ],
)
def test_polite_or_unneeded_piece(text):
    parsed = directions.parse(text, _timeline())
    assert [c["decision"]["id"] for c in parsed["changes"]] == ["cut:0000000003"]


@pytest.mark.parametrize("text", ["Could we go for punchier subtitles?", "I don't need all that zooming."])
def test_ambiguous_wish_reaches_kind_which_can_still_say_nothing(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "nothing"})
    got = conversation.turn(ctx, "change", text, 1, None, None)
    assert len(local[3]) == 1 and "nothing" in _schema(local[3][0])["properties"]["kind"]["enum"]
    assert not got["next"] and not (ctx.take / "edits.json").exists()


@pytest.mark.parametrize(
    "text",
    [
        "Could we find out how long the intro is?",
        "Can I see which clips got cut?",
        "Would you tell me why the music stops?",
        "I don't need you to drop the last clip.",
        "I don't need to disable subtitles.",
        "I don't need the captions changed.",
        "Could we maybe skip the first clip?",
        "Not sure we need the music.",
        "Those subtitles look fantastic!",
    ],
)
def test_information_praise_and_doubts_still_stop(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1))
    got = conversation.turn(ctx, "change", text, 1, None, None)
    assert not local[3] and got["reply"]["text"] == directions.UNCHANGED
    assert not (ctx.take / "feedback.json").exists() and not (ctx.take / "edits.json").exists()


@pytest.mark.parametrize(
    "text,key,value",
    [
        ("Keep each graphic visible for seven seconds", "graphics.hold", 7),
        ("Let me pick among six thumbnails", "thumbnails.count", 6),
        ("I'd like three shorts from that", "shorts.count", 3),
        ("I'd like a single short", "shorts.count", 1),
        ("Cap the length of each short at 45 seconds", "shorts.max_s", 45),
        ("Aim for two lines per subtitle", "captions.lines", 2),
        ("Cap zooming at three per minute", "moves.max_per_min", 3),
        ("At most two whooshes a minute", "sound.sfx_max_per_min", 2),
        ("No more than 2 clicks per minute", "sound.sfx_max_per_min", 2),
        ("Set the loudness to -18 LUFS", "audio.target_lufs", -18),
        ("Give me 0.8 seconds of lead-in", "cut.lead_in", 0.8),
    ],
)
def test_numbered_request_offers_the_unlocked_setting(project, local, text, key, value):
    from rushes import request_model, style_notes

    ctx, pack = project
    names = {request_model.NAMES.get(k, style_notes.label(k).lower()): k for k in feedback.model_keys(ctx.profile)}
    if ctx.profile.get(key) == value:
        ctx.profile.values[key] = 2
    name = next(n for n, k in names.items() if k == key)
    _answers(local, {"kind": "setting"}, {"setting": name}, {"value": value})
    _, values, warns = feedback.propose(llm.Provider(local[0]), pack, {"direction": True, "text": text}, ctx.profile)
    assert values == {key: value} and not warns
    menu = _schema(local[3][1])["properties"]["setting"]["enum"]
    assert name in menu and request_model.NONE in menu


@pytest.mark.parametrize(
    "text,word",
    [
        ("Make the thumbnails more striking", "thumbnail"),
        ("Lose those whooshes", "sound effects"),
        ("Make the zooming gentler", "zoom"),
        ("Change the first clip around", "clip"),
    ],
)
def test_unread_request_gets_one_related_working_example(project, local, text, word):
    ctx, pack = project
    _answers(local, {"kind": "nothing"})
    got = conversation.turn(ctx, "change", text, 1, None, None)
    msg = got["reply"]["text"]
    assert "understand" in msg and msg.count("“") == 1
    example = msg.split("“")[1].split("”")[0]
    assert word in example and directions.parse(example, pack)["understood"]
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_proposal_shows_the_actual_number_even_when_the_model_got_it_wrong(project, local):
    ctx, _ = project
    ctx.profile.values["thumbnails.count"] = 1
    _answers(local, {"kind": "setting"}, {"setting": "number of thumbnails"}, {"value": 3})
    got = conversation.turn(ctx, "change", "Let me choose between five thumbnails", 0, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()
    assert len(local[3]) == 3 and got["proposal"]["changes"][0]["profile"] == {"thumbnails.count": 3}
    assert "number of thumbnails to 3" in got["reply"]["text"]


def test_unrecognised_setting_says_so_and_gives_a_working_example(project, local):
    ctx, _ = project
    _answers(local, {"kind": "setting"}, {"setting": "none of these"})
    got = conversation.turn(ctx, "change", "Can we have warmer subtitles?", 0, None, None)
    assert len(local[3]) == 2 and "understand" in got["reply"]["text"] and "subtitle" in got["reply"]["text"]
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_even_the_full_setting_menu_for_a_short_request_is_small(project, local):
    ctx, _ = project
    _answers(local, {"kind": "setting"}, {"setting": "none of these"})
    got = conversation.turn(ctx, "change", "Make it pop.", 0, None, None)
    assert not got["next"]
    body = local[3][-1]
    system, user = (m["content"] for m in body["messages"])
    assert len("\n\n".join((system, user, json.dumps(_schema(body)))).encode()) < 600 * 4


@pytest.mark.parametrize(
    "text",
    [
        "Lose the greeting and music",
        "Lose the greeting and the background music",
        "Lose the greeting with the music off",
        "Lose the greeting without any music",
        "Lose the greeting music off",
        "Lose the greeting make the music calmer",
        "Lose the greeting — use calmer music",
        "Lose the greeting while softening the music",
    ],
)
def test_missing_or_uncertain_clause_boundary_never_applies_half_or_all(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "both"}, _pieces(1), {"setting": "music mood"}, {"value": "calm"})
    got = conversation.turn(ctx, "change", text, 0, None, None)
    assert got.get("proposal") and not got["next"]
    assert not (ctx.take / "edits.json").exists()
    assert all(text in body["messages"][1]["content"] for body in local[3])


def test_misclassified_mixed_request_without_a_join_cannot_apply_the_setting_alone(project, local):
    ctx, _ = project
    _answers(local, {"kind": "setting"}, {"setting": "music mood"}, {"value": "calm"})
    got = conversation.turn(ctx, "change", "Lose the greeting make the music calmer", 0, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_numbered_cut_does_not_get_counted_as_a_setting_value(project, local):
    ctx, _ = project
    _answers(local, {"kind": "both"}, _pieces(2), {"setting": "number of thumbnails"}, {"value": 5})
    got = conversation.turn(ctx, "change", "Ditch clip 2 and let me pick from five thumbnails", 0, None, None)
    assert not got["next"] and not (ctx.take / "edits.json").exists()
    assert got["proposal"]["changes"][-1]["profile"] == {"thumbnails.count": 5}


@pytest.mark.parametrize("text", ["I don't need chapters", "I do not need the chapters"])
def test_declined_setting_is_a_switch_not_a_cut(project, local, text):
    ctx, _ = project
    assert conversation.turn(ctx, "change", text, 0, None, None)["next"]
    assert not local[3] and read_artifact(ctx.take / "edits.json", "edits")["profile"] == {"plan.chapters": False}


@pytest.mark.parametrize(
    "text",
    [
        "I don't need the intro shortened.",
        "Could we tell how long the cut is?",
        "Would you mind explaining the last cut?",
        "Can I get a list of the clips?",
    ],
)
def test_information_and_declining_an_action_do_not_ask_the_model(project, local, text):
    ctx, _ = project
    _answers(local, {"kind": "parts"}, _pieces(1))
    got = conversation.turn(ctx, "change", text, 0, None, None)
    assert got["reply"]["text"] == directions.UNCHANGED and not local[3]


def test_a_locked_count_is_not_offered(project, local):
    ctx, _ = project
    ctx.profile.values["locks"] = ["shorts.count"]
    _answers(local, {"kind": "setting"}, {"setting": "none of these"})
    got = conversation.turn(ctx, "change", "I'd like a selection of five shorts", 0, None, None)
    assert "number of shorts" not in _schema(local[3][1])["properties"]["setting"]["enum"]
    assert not got["next"] and not (ctx.take / "edits.json").exists()


def test_small_setting_questions_still_respect_the_available_window(project, local):
    ctx, _ = project
    local[1]["/v1/models"]["data"][1]["meta"]["n_ctx"] = 1100
    _answers(local, {"kind": "setting"}, {"setting": "music mood"}, {"value": "calm"})
    got = conversation.turn(ctx, "change", "Use a calmer backing track.", 0, None, None)
    assert got.get("proposal") and not got["next"] and len(local[3]) == 3
    for body in local[3]:
        system, user = (m["content"] for m in body["messages"])
        assert len(skill_guides._request(system, "", user, _schema(body)).encode()) + body["max_tokens"] + 128 <= 1100


@pytest.mark.parametrize("mode", ["accept", "dismiss"])
def test_person_can_act_once_on_the_exact_proposal_after_reload(project, local, mode):
    from rushes.contract import RushesError

    ctx, _ = project
    feedback.save(ctx.take, ctx.outdir, {"profile": {"captions.bold": True}}, ctx.profile)
    _answers(local, {"kind": "both"}, _pieces(4), {"setting": "music on or off"}, {"value": "none"})
    before = conversation.turn(ctx, "change", "Lose the sign-off and silence the music", None, None, None)
    reply = conversation.history(ctx.take)["messages"][-1]
    assert reply["proposed"] and reply["text"] == "I propose to remove the piece “Thanks for watching” and turn music off."
    assert not before["next"] and not (ctx.take / "edits.json").exists()
    assert feedback.read_doc(ctx.take)["profile"] == {"captions.bold": True}
    before["proposal"]["changes"].clear()
    action = "Make change" if mode == "accept" else "Leave it"
    after = conversation.turn(ctx, mode, action, None, reply["id"], None)
    assert not conversation.history(ctx.take)["messages"][1].get("proposed")
    with pytest.raises(RushesError, match="no longer available"):
        conversation.turn(ctx, "accept", "Make change", None, reply["id"], None)
    assert len(local[3]) == 4
    if mode == "dismiss":
        assert not after["next"] and not (ctx.take / "edits.json").exists()
        assert feedback.read_doc(ctx.take)["profile"] == {"captions.bold": True}
    else:
        assert after["next"] and after["reply"]["undoable"]
        edits = read_artifact(ctx.take / "edits.json", "edits")
        assert edits["cut"] == [3] and edits["profile"] == {"sound.music": "none"}
        conversation.turn(ctx, "undo", "Undo", None, None, after["reply"]["id"])
        assert not read_artifact(ctx.take / "edits.json", "edits").get("cut")


@pytest.mark.parametrize("changed", ["rev", "stale", "missing", "locked"])
def test_accept_rechecks_every_change_before_writing(project, local, changed):
    ctx, pack = project
    _answers(local, {"kind": "both"}, _pieces(4), {"setting": "music on or off"}, {"value": "none"})
    reply = conversation.turn(ctx, "change", "Lose the sign-off and silence the music", None, None, None)["reply"]
    if changed == "missing":
        pack["cuts"].pop(0)
    elif changed == "locked":
        ctx.profile.values["locks"] = ["sound.music"]
    else:
        pack["cuts"][0][changed] = True if changed == "stale" else "87654321"
    result = conversation.turn(ctx, "accept", "Make change", None, reply["id"], None)
    assert "unchanged" in result["reply"]["text"] and not result["next"]
    assert not (ctx.take / "edits.json").exists() and not (ctx.take / "feedback.json").exists()


@pytest.mark.parametrize(
    "first,last,remove,review",
    [
        ("openai", "openai", [4], False),
        ("anthropic", "anthropic", [4], False),
        ("openai", "anthropic", [1, 2, 3], True),
        ("openai-compatible", "openai", [4], True),
        ("openai", "openai-compatible", [4], True),
        ("other", "other", [4], True),
        (None, None, [4], True),
    ],
)
def test_only_known_cloud_answers_can_apply_directly(project, monkeypatch, first, last, remove, review):
    ctx, _ = project
    ctx.profile.values.update({"llm.provider": "openai", "llm.routing": "best"})
    answers = iter([(first, {"kind": "parts"}), (last, _pieces(*remove))])

    def ask(provider, system, user, *args, **kwargs):
        assert "Thanks for watching" not in user
        service, result = next(answers)
        provider.answered = {"provider": service}
        return result

    monkeypatch.setattr(llm, "ask_json", ask)
    result = conversation.turn(ctx, "change", "Lose the slow bits", 0, None, None)
    assert bool(result.get("proposal")) == review
    assert bool(result["next"]) != review
    assert (ctx.take / "edits.json").exists() != review


def test_cli_prints_a_working_accept_command(project, local, monkeypatch, capsys):
    import shlex

    from rushes import cli

    ctx, _ = project
    ctx.outdir = ctx.outdir.rename(ctx.take / "my run")
    monkeypatch.setattr(cli, "_load", lambda args: ctx.profile)
    _answers(local, {"kind": "parts"}, _pieces(4))
    args = ["thread", "say", str(ctx.take), "--out", str(ctx.outdir), "--propose", "--text", "Lose the sign-off"]
    assert cli.main(args) == 0
    output = capsys.readouterr().out
    assert "Thanks for watching" in output and not (ctx.take / "edits.json").exists()
    command = shlex.split(output.splitlines()[-1])
    assert command[:3] == ["rushes", "thread", "accept"]
    assert cli.main(command[1:]) == 0 and len(local[3]) == 2
    assert read_artifact(ctx.take / "edits.json", "edits")["cut"] == [3]


def test_mcp_say_returns_the_same_proposal(project, local, monkeypatch):
    from rushes import cli
    from rushes.agent.next_step import Guide, Memory
    from rushes.agent.tools import argv_for

    ctx, _ = project
    monkeypatch.setattr(cli, "_load", lambda args: ctx.profile)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    (ctx.take / "_rushes").mkdir()
    ctx.outdir.rename(ctx.take / "_rushes" / ctx.profile.name)
    _answers(local, {"kind": "parts"}, _pieces(4))
    args = {"take": ctx.take.name, "text": "Lose the sign-off", "propose": True}
    result, rc = cli.call(argv_for("rushes_say", args, ctx.take.parent))
    assert rc == 0, result
    guide = Guide(ctx.take.parent, Memory(), lambda task: None, lambda: [])
    (next_step,) = guide.after("rushes_say", args, result)
    assert "Make change" in next_step["ask_person"]
    data = result["data"]
    assert data["proposal"]["changes"][0]["say"] == "Remove the piece “Thanks for watching”"
    assert not data["next"] and not (ctx.take / "edits.json").exists()


@pytest.mark.parametrize(
    "words", ["Maybe off", "Might turn them off", "Later, off", "Not sure", "Off?", "Could you turn them off?"]
)
def test_uncertain_answer_stays_unchanged_even_with_a_recognised_subject(project, local, words):
    ctx, _ = project
    got = conversation.turn(ctx, "change", "Captions: off", None, None, None, words)
    assert got["reply"]["status"] == "unchanged" and not got.get("proposal") and not got["next"]
    assert not local[3] and not (ctx.take / "edits.json").exists()


def test_proposal_quotes_only_the_spoken_words_of_each_piece(project, local):
    ctx, pack = project
    pack["cuts"][0]["words"] = [
        {"ref": f"main:{n}", "src0": 40 + n, "src1": 41 + n, "text": word, "out": n == 0}
        for n, word in enumerate(["Um", "Thanks", "again!"])
    ]
    _answers(local, {"kind": "parts"}, _pieces(4))
    result = conversation.turn(ctx, "change", "Lose the sign-off", None, None, None)
    assert result["reply"]["text"] == "I propose to remove the piece “Thanks again”."
    assert not (ctx.take / "edits.json").exists()
