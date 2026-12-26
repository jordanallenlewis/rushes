"""Style notes to profile values (#391): the phrasebook, the mapping shown, and --write into the user's own profile."""

from __future__ import annotations

import json
import tomllib

import jsonschema
import pytest

from rushes import llm
from rushes import profiles as P
from rushes import style_notes as sn
from rushes.contract import RushesError
from rushes.setkeys import SAFE_SET_KEYS

MINE = """# my house style: comments stay
description = "mine"
extends = "talking-head"

[captions]
max_chars = 28  # my line length
"""


@pytest.mark.parametrize(
    "wish",
    ["avoid hard cuts", "avoiding hard cuts", "I hate hard cuts", "I dislike hard cuts", "I can't stand hard cuts",
     "skip the hard cuts", "fewer hard cuts", "less hard cuts", "too many hard cuts", "a whip instead of hard cuts",
     "avoid straight cuts only", "avoid soft cuts", "too many zooms", "too many sound effects", "I hated the big captions",
     "I detest big captions", "get rid of the big captions", "stop using big captions", "I didn't like the big captions", "less big captions", "less loud music", "fewer graphics", "less energetic zooms",
     "avoid really big captions", "avoid overly loud music", "avoid so many zooms", "avoid: hard cuts", "avoid \"big captions\"", "avoid a whip into b-roll", "avoid big captions"],
)  # fmt: skip
def test_a_dislike_never_asks_for_what_it_names(wish) -> None:
    assert sn.map_phrase(sn.phrases(wish)[0]) == []


@pytest.mark.parametrize(
    "effect", ["cross-dissolves", "quick dissolves", "a short soft cut", "effects like slow dissolves", "0.25 second dissolves"]
)
@pytest.mark.parametrize("where", ["into B-roll", "out of B-roll", "between chapters", "at the bumpers"])
def test_avoid_still_applies_to_a_transition_with_a_description(effect, where):
    guess = _Model({"rows": []})
    d = sn.propose(P.load("talking-head"), f"Avoid {effect} {where}.", guess)
    assert not d["rows"] and not d["unchanged"] and not guess.calls
    assert len(d["unmapped"]) == 1 and "No settings changed" in sn.text_report(d)


@pytest.mark.parametrize(
    ("wish", "key"),
    [("I hate dissolves: hard cuts only", "transitions.cut"), ("instead of dissolves use hard cuts", "transitions.cut"),
     ("I hate jump cuts so use soft cuts", "transitions.cut"), ("less talking more b-roll", "broll.max_per_min"),
     ("avoid fades: hard cuts only", "transitions.cut"), ("avoid fades I prefer hard cuts", "transitions.cut"),
     ("fewer dissolves more hard cuts", "transitions.cut"), ("skip the pauses with tight cuts", "cut.max_pause"),
     ("less background music", "sound.music_under_db"), ("less music under the voice", "sound.music_under_db")],
)  # fmt: skip
def test_a_dislike_is_about_the_next_words_only(wish, key) -> None:
    assert key in {e["key"] for e in sn.map_phrase(sn.phrases(wish)[0])}


def test_what_is_already_so_is_said_in_a_sentence(tmp_path) -> None:
    _d, prof = _mine(tmp_path, 'extends = "talking-head"\n[transitions]\ncut = { style = "none" }\n')
    assert [r["says"] for r in sn.propose(prof, "hard cuts")["unchanged"]] == ["At cuts: a straight cut"]


def test_a_wish_after_a_dislike_still_counts() -> None:
    got = {e["key"]: e["value"] for p in sn.phrases("I hate fades, hard cuts only and no music") for e in sn.map_phrase(p)}
    assert got["transitions.cut"] == {"style": "none"} and got["sound.music"] == "none"
    assert sn.map_phrase("fewer zooms")[0]["key"] == "moves.max_per_min"


@pytest.mark.parametrize(
    "wish",
    [
        "I hate zooms and hard cuts",
        "I hate zooms and also hard cuts",
        "Avoid zooms, and also soft cuts between chapters",
        "I dislike zooms and hard cuts and also big captions",
        "I dislike zooms, and hard cuts",
        "Avoid zooms and hard cuts",
        "I don't want zooms and hard cuts and big captions",
        "I can't stand zooms and loud music",
    ],
)
def test_a_list_of_dislikes_stays_unset(wish):
    guess = _Model({"rows": []})
    d = sn.propose(P.load("talking-head"), wish, guess)
    assert not d["rows"] and not d["unchanged"] and not guess.calls
    assert len(d["unmapped"]) == 1 and "No settings changed" in sn.text_report(d)


@pytest.mark.parametrize(
    "next_wish",
    ["but use hard cuts", "and I want hard cuts", "and please use hard cuts", "and want hard cuts", "and I love hard cuts"],
)
def test_a_new_request_after_a_dislike_still_counts(next_wish):
    d = sn.propose(P.load("talking-head"), f"I hate zooms {next_wish}.")
    assert [r["key"] for r in d["rows"]] == ["transitions.cut"]


@pytest.mark.parametrize(
    "request_words", ["I'd like", "I’d like", "we'd like", "we’d also like", "also I’d like", "I'd really like", "I would like"]
)
def test_a_contracted_request_ends_the_dislike(request_words):
    d = sn.propose(P.load("talking-head"), f"I hate zooms and {request_words} big captions.")
    assert d["unmapped"] == ["i hate zooms"]
    assert {r["key"]: r["proposed"] for r in d["rows"]} == {"captions.size": pytest.approx(0.0936)}


def _mine(tmp_path, body: str = MINE):
    d = tmp_path / "profiles"
    d.mkdir(exist_ok=True)
    (d / "mine.toml").write_text(body)
    return d, P.load("mine", [str(d)])


class _NoModel:
    enabled = False


def test_phrases_split_at_punctuation_and_conjunctions():
    assert sn.phrases("Tight cuts, big bold captions and no music.\nNo B-roll!") == [
        "tight cuts",
        "big bold captions",
        "no music",
        "no b-roll",
    ]


def test_phrasebook_maps_one_sentence_with_the_mapping_shown(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "tight cuts, big bold captions, no music")
    rows = {r["key"]: r for r in d["rows"]}
    assert rows["cut.max_pause"] == {
        "phrase": "tight cuts",
        "key": "cut.max_pause",
        "current": 0.9,
        "proposed": 0.5,
        "why": "a lower pause limit tightens the pacing",
        "source": "phrasebook",
        "label": "Longest pause kept (s)",
        "sure": True,
        "says": "Pauses of at most 0.5 s instead of 0.9",
        "conflicts": [],
    }
    assert rows["captions.size"]["proposed"] == pytest.approx(0.0936) and rows["captions.size"]["phrase"] == "big bold captions"
    assert rows["sound.music"]["proposed"] == "none"
    assert [r["key"] for r in d["unchanged"]] == ["captions.bold"]  # already bold: shown, not proposed
    assert d["unmapped"] == [] and d["blocked_by_lock"] == []
    text = sn.text_report(d)
    assert 'you said "tight cuts", so cut.max_pause goes from 0.9 to 0.5' in text
    assert "nothing written" in text


def test_at_most_never_loosens_a_value_that_is_already_tighter(tmp_path):
    _d, prof = _mine(tmp_path, MINE + "\n[cut]\nmax_pause = 0.3\n")
    d = sn.propose(prof, "tight cuts")
    assert d["rows"] == [] and d["unchanged"][0]["current"] == 0.3


def test_fewer_and_add_follow_the_current_value_inside_the_schema_bounds(tmp_path):
    _d, prof = _mine(tmp_path, MINE + "\n[moves]\nmax_per_min = 6\n\n[sound]\nmusic_under_db = 39\n")
    rows = {r["key"]: r["proposed"] for r in sn.propose(prof, "fewer zooms; quieter music")["rows"]}
    assert rows["moves.max_per_min"] == 3
    assert rows["sound.music_under_db"] == 40  # 39 + 3, held at the schema's maximum


def test_negated_phrase_is_unmapped_not_turned_round(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "i don't want big captions")
    assert d["rows"] == [] and d["unmapped"] == ["i don't want big captions"]


def test_unknown_phrase_is_unmapped_and_no_model_says_so(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "warm and friendly, no music", _NoModel())
    assert d["unmapped"] == ["warm", "friendly"]
    assert [r["key"] for r in d["rows"]] == ["sound.music"]
    assert any("provider" in w for w in d["warnings"])


def test_two_phrases_on_one_key_keep_the_first_and_list_the_conflict(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "big captions, small captions")
    assert [(r["key"], r["proposed"]) for r in d["rows"]] == [("captions.size", pytest.approx(0.0936))]
    assert d["conflicts"][0]["phrase"] == "small captions" and d["conflicts"][0]["kept"] == "big captions"


def test_locked_key_is_blocked_not_proposed(tmp_path):
    _d, prof = _mine(tmp_path, 'locks = ["sound.music"]\n' + MINE)
    d = sn.propose(prof, "no music, tight cuts")
    assert [r["key"] for r in d["blocked_by_lock"]] == ["sound.music"]
    assert [r["key"] for r in d["rows"]] == ["cut.max_pause"]


def test_every_phrasebook_value_validates_on_the_base_profile():
    prof = P.load("talking-head")
    for e in sn.phrasebook():
        if e["op"] == "none":
            continue
        v = sn.value(e, prof.get(e["key"]))
        assert P.value_errors(prof, {e["key"]: v}) == [], e["pattern"]
        assert e["key"] in P.known_keys()


class _Model:
    enabled = True

    def __init__(self, reply: dict):
        self.reply, self.calls = reply, []

    def complete(self, system, user, schema=None, **_kw):
        self.calls.append(user)
        return json.dumps(self.reply)


def test_model_maps_what_the_phrasebook_missed_and_bad_values_never_pass(tmp_path):
    _d, prof = _mine(tmp_path)
    m = _Model({"rows": [{"n": 1, "key": "captions.bold", "value": False}]})
    d = sn.propose(prof, "warm, no music", m)
    assert [r["source"] for r in d["rows"]] == ["phrasebook", "model"] and d["unmapped"] == []
    assert [r["sure"] for r in d["rows"]] == [True, False]  # what a model guessed is never taken for granted
    assert "1. warm" in m.calls[0] and "no music" not in m.calls[0].split("Wishes:")[1]
    bad = _Model({"rows": [{"n": 1, "key": "captions.size", "value": 9}]})
    d = sn.propose(prof, "warm", bad)
    assert d["rows"] == [] and d["unmapped"] == ["warm"]  # listed as not set, never dropped in silence


def test_cli_proposes_and_writes_nothing_without_write(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    before = (d / "mine.toml").read_text()
    rc = main(["profile", "notes", "mine", "--profile-path", str(d), "--text", "tight cuts, no music", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and {r["key"] for r in env["data"]["rows"]} == {"cut.max_pause", "sound.music"}
    assert (d / "mine.toml").read_text() == before


def test_cli_write_accept_keeps_comments_and_stores_the_notes(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    args = ["profile", "notes", "mine", "--profile-path", str(d), "--text", "tight cuts, no music", "--write"]
    rc = main([*args, "--accept", "sound.music"])
    out = capsys.readouterr().out
    text = (d / "mine.toml").read_text()
    doc = tomllib.loads(text)
    assert rc == 0 and "wrote 2 key(s)" in out
    assert doc["sound"]["music"] == "none" and "cut" not in doc
    assert doc["style"]["notes"] == "tight cuts, no music"
    assert doc["provenance"]["sound.music"] == 'style note "no music"' and "locks" not in doc
    assert "# my house style: comments stay" in text and "# my line length" in text
    assert P.load("mine", [str(d)]).get("sound.music") == "none"


def test_cli_maps_the_profiles_own_style_notes_and_refuses_a_builtin(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path, MINE + '\n[style]\nnotes = "no music"\n')
    assert main(["profile", "notes", "mine", "--profile-path", str(d), "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)["data"]["rows"]] == ["sound.music"]
    assert main(["profile", "notes", "talking-head", "--text", "no music", "--write", "--json"]) != 0
    env = json.loads(capsys.readouterr().out)
    assert not env["ok"] and "built-in" in env["error"]["message"]


def test_accept_naming_no_row_is_refused(tmp_path):
    from rushes.profile_proposal import select

    with pytest.raises(RushesError, match="cut.nope"):
        select([{"key": "cut.max_pause"}], "cut.nope")


def test_common_wishes_need_no_model(tmp_path):
    _d, prof = _mine(tmp_path)
    text = (
        "relaxed pace, cut the ums, keep my jokes, short captions, colour the numbers, a few zooms on my face, "
        "quiet warm music, almost no sound effects, even out the light, no background blur, chapter cards, one short"
    )
    d = sn.propose(prof, text)
    got = {r["key"]: r["proposed"] for r in [*d["rows"], *d["unchanged"]]}
    assert got["moves.max_per_min"] == 3 and got["sound.music_mood"] == "warm" and got["bokeh.enabled"] is False
    assert got["captions.highlight"] == "keywords" and got["picture.exposure"] == "match" and got["shorts.count"] == 1
    assert "sound.sfx" not in got and got["sound.sfx_max_per_min"] >= 1  # almost none is not none
    assert d["unmapped"] == ["keep my jokes"]


def test_a_wish_without_a_setting_is_listed_and_no_model_is_asked_to_guess(tmp_path):
    _d, prof = _mine(tmp_path)
    m = _Model({"rows": [{"n": 1, "key": "cut.key_pause", "value": 0.4}]})
    d = sn.propose(prof, "keep my jokes", m)
    assert m.calls == [] and d["rows"] == [] and d["unmapped"] == ["keep my jokes"]


def test_long_notes_in_markdown_are_split_at_lines_and_headings_wish_nothing():
    wrapped = "I walk and talk to the camera and I would like the whole edit to\nfeel like a walk with me"
    assert sn.phrases(f"# My style\n\n- tight cuts\n- no music\n\n{wrapped}") == [
        "tight cuts",
        "no music",
        "i walk",
        "talk to the camera",
        "i would like the whole edit to feel like a walk with me",
    ]


def test_the_model_reply_is_bounded_and_can_only_name_real_keys_and_options():
    """The 3-minute wait ended in cut-off JSON: every row repeated a long phrase and a reason, up to the token limit."""
    schema = sn._schema(3)
    row = {"n": 3, "key": "captions.highlight", "value": "keywords"}
    longest = max(len(json.dumps({"n": 80, "key": k, "value": "x" * 12})) for k in sn.MODEL_KEYS)
    assert schema["properties"]["rows"]["maxItems"] * longest / 2.5 < sn.MODEL_TOKENS * 1.0  # 2.5 characters a token
    jsonschema.validate({"rows": [row]}, schema)
    for bad in ({**row, "value": "numbers"}, {**row, "key": "captions.colour"}, {**row, "n": 4}, {**row, "why": "x"}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"rows": [bad]}, schema)
    assert set(sn.MODEL_KEYS) <= SAFE_SET_KEYS and all(sn.about(k) for k in sn.MODEL_KEYS)


def test_the_model_question_has_one_time_limit_and_a_failure_is_a_plain_sentence(tmp_path, monkeypatch):
    seen = {}

    def slow(self, system, user, schema=None, **_kw):
        seen.update(timeout=self.cfg["timeout"], max_tokens=self.cfg["max_tokens"], calls=seen.get("calls", 0) + 1)
        return '{"rows": [{"n": 1, "key'  # cut off in the middle

    monkeypatch.setattr(llm, "probe", lambda *_a, **_k: (True, "local"))
    monkeypatch.setattr(llm.Provider, "complete", slow)
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "warm, no music", llm.Provider({"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1"}))
    assert seen["calls"] == 1 and 0 < seen["timeout"] <= sn.MODEL_SECONDS <= 60 and seen["max_tokens"] == sn.MODEL_TOKENS
    assert [r["key"] for r in d["rows"]] == ["sound.music"] and d["unmapped"] == ["warm"]
    assert d["ai"]["state"] == "failed" and not any(c in d["ai"]["message"] for c in "{}[]_")


def test_cli_writes_the_approved_rows_and_never_asks_again(tmp_path, capsys, monkeypatch):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    monkeypatch.setattr(sn, "propose", lambda *_a, **_k: pytest.fail("mapped again: the second answer can differ"))
    rows = json.dumps([{"key": "moves.max_per_min", "value": 3, "phrase": "a few zooms"}])
    args = ["profile", "notes", "mine", "--profile-path", str(d), "--text", "a few zooms", "--write", "--json"]
    assert main([*args, "--rows", rows]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["saved"] == {"moves.max_per_min": 3, "style.notes": "a few zooms"}
    doc = tomllib.loads((d / "mine.toml").read_text())
    assert doc["moves"]["max_per_min"] == 3 and doc["provenance"]["moves.max_per_min"] == 'style note "a few zooms"'
    before = (d / "mine.toml").read_text()
    for bad in (
        '[{"key": "llm.base_url", "value": "http://x"}]',
        '[{"key": "moves.max_per_min", "value": 99}]',
        "[]",
        "{",
        '[{"key": 1}]',
    ):
        assert main([*args, "--rows", bad]) != 0
        assert not json.loads(capsys.readouterr().out)["ok"]
    assert (d / "mine.toml").read_text() == before


def test_explain_names_each_setting_in_words(capsys):
    from rushes.cli import main

    assert main(["profile", "explain", "talking-head", "--keys", "cut.max_pause", "captions.halo_above", "--json"]) == 0
    rows = {r["key"]: r for r in json.loads(capsys.readouterr().out)["data"]}
    assert rows["cut.max_pause"]["label"] == "Longest pause kept (s)"
    assert rows["cut.max_pause"]["about"] == "Pauses longer than this are tightened"
    assert rows["captions.halo_above"]["label"] == "Captions: halo above" and rows["captions.halo_above"]["about"]


def test_saving_a_profile_from_the_studio_keeps_approved_notes(tmp_path):
    from rushes.profile_builder import build_profile

    doc = tomllib.loads(
        build_profile({"name": "Mine", "base_profile": "vlog"}, {"cut.fillers": "remove", "style.notes": "cut the ums"})
    )
    assert doc["cut"]["fillers"] == "remove" and doc["style"]["notes"] == "cut the ums"


@pytest.mark.parametrize("look", ["fades", "crossfades", "dissolves", "transitions"])
@pytest.mark.parametrize(
    "where, key",
    [("into B-roll", "broll_in"), ("out of the clips", "broll_out"), ("between chapters", "chapter"), ("at bumpers", "bumper")],
)
def test_no_fades_stays_at_the_named_join(look, where, key):
    d = sn.propose(P.load("talking-head"), f"No {look} {where}.")
    assert {r["key"]: r["proposed"] for r in d["rows"]} == {f"transitions.{key}": {"style": "none"}}


@pytest.mark.parametrize("separator", [" ", ", ", ",", " — ", "; ", ": ", " please, "])
def test_a_punctuated_exception_stays_with_its_rule(separator):
    text = f"Hard cuts everywhere{separator}except a quick whip into B-roll."
    d = sn.propose(P.load("talking-head"), text)
    assert {r["key"]: r["proposed"]["style"] for r in d["rows"]} == {
        "transitions.cut": "none",
        "transitions.broll_in": "whip",
        "transitions.broll_out": "none",
        "transitions.layout": "none",
        "transitions.bumper": "none",
    }
    assert not d["conflicts"]


@pytest.mark.parametrize("wish", ["soft cuts only", "soft cuts everywhere", "blended edits for me"])
def test_a_soft_cut_without_a_named_join_still_applies_to_ordinary_cuts(wish):
    assert [e["key"] for e in sn.map_phrase(wish)] == ["transitions.cut"]


@pytest.mark.parametrize(
    "where, key",
    [
        ("into B-roll", "broll_in"),
        ("out of my clips", "broll_out"),
        ("between chapters", "chapter"),
        ("at the bumpers", "bumper"),
    ],
)
@pytest.mark.parametrize("rule", ["", "Hard cuts everywhere, except "])
def test_a_soft_cut_stays_at_the_named_join(where, key, rule):
    d = sn.propose(P.load("talking-head"), f"{rule}a soft cut {where}.")
    got = {r["key"]: r["proposed"]["style"] for r in d["rows"]}
    expected = {f"transitions.{k}": "none" for k in ("cut", "broll_in", "broll_out", "layout", "bumper")} if rule else {}
    assert got == expected | {f"transitions.{key}": "dissolve"}
    assert not d["conflicts"]


@pytest.mark.parametrize("sep", [" and ", ", and "])
def test_two_exceptions_override_their_own_joins(sep):
    text = f"Hard cuts everywhere, except a whip into B-roll{sep}a whip out of B-roll."
    d = sn.propose(P.load("talking-head"), text)
    assert {r["key"]: r["proposed"]["style"] for r in d["rows"]} == {
        "transitions.cut": "none",
        "transitions.broll_in": "whip",
        "transitions.broll_out": "whip",
        "transitions.layout": "none",
        "transitions.bumper": "none",
    }
    assert not d["conflicts"]


@pytest.mark.parametrize("sep", [", and ", " and ", ", ", " and also "])
def test_three_exceptions_override_their_own_joins(sep):
    text = f"Hard cuts everywhere except a whip into B-roll, a whip out of B-roll{sep}soft cuts between chapters."
    d = sn.propose(P.load("talking-head"), text)
    assert {r["key"]: r["proposed"]["style"] for r in d["rows"]} == {
        "transitions.cut": "none",
        "transitions.broll_in": "whip",
        "transitions.broll_out": "whip",
        "transitions.layout": "none",
        "transitions.bumper": "none",
        "transitions.chapter": "dissolve",
    }
    assert not d["conflicts"]


@pytest.mark.parametrize("sep", [" and ", ", but ", ", also ", ", plus ", ",\n"])
def test_an_independent_wish_after_an_exception_still_counts(sep):
    d = sn.propose(P.load("talking-head"), f"Hard cuts everywhere except a whip into B-roll{sep}no music.")
    got = {r["key"]: r["proposed"] for r in d["rows"]}
    assert got["sound.music"] == "none" and got["transitions.broll_in"]["style"] == "whip"


def test_a_separate_dislike_does_not_cancel_the_exceptions():
    d = sn.propose(P.load("talking-head"), "Hard cuts everywhere except a whip into B-roll, I hate big captions.")
    assert d["unmapped"] == ["i hate big captions"]
    assert {r["key"]: r["proposed"]["style"] for r in d["rows"]}["transitions.broll_in"] == "whip"


@pytest.mark.parametrize(
    "exception",
    [
        "soft cuts during the story",
        "a whip into B-roll and something else",
        "a whip into B-roll and a soft cut into B-roll",
        "a whip into B-roll, a soft cut into B-roll, and soft cuts between chapters",
        "a whip into B-roll, something else, and soft cuts between chapters",
        "soft cuts",
    ],
)
def test_an_unclear_list_of_exceptions_leaves_the_whole_wish_unset(exception):
    guess = _Model({"rows": []})
    d = sn.propose(P.load("talking-head"), f"Hard cuts everywhere except {exception}.", guess)
    assert not d["rows"] and not guess.calls and len(d["unmapped"]) == 1
    assert "No settings changed" in sn.text_report(d)


@pytest.mark.parametrize(
    "wish",
    [
        "I hate: hard cuts",
        "I hate it when there are hard cuts",
        "I dislike videos with big captions",
        "I hate seeing soft cuts",
        "I can't stand it when you use straight cuts",
        "No fades near the end of the talk",
        "Hard cuts everywhere, except during the story",
        "Hard cuts when the speaker pauses",
        "No fades on the intro",
    ],
)
def test_unclear_or_unwanted_edits_are_left_unset(wish):
    guess = _Model({"rows": [{"n": 1, "key": "transitions.style", "value": "cut"}]})
    d = sn.propose(P.load("talking-head"), wish, guess)
    assert not d["rows"] and d["unmapped"] and not guess.calls
    assert "No settings changed" in sn.text_report(d)


@pytest.mark.parametrize("wish", ["No fades please", "Only straight cuts please", "Hard cuts everywhere please"])
def test_a_global_wish_can_end_in_please(wish):
    assert len(sn.map_phrase(sn.phrases(wish)[0])) == 5


def test_transitions_in_words_and_their_exception(tmp_path):
    """The sentence of rushes#394, said once: straight cuts everywhere, and one kind that differs."""
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[transitions]\nbroll_in = { style = "zoom" }\n')
    prof = P.load("mine", [str(tmp_path)])
    d = sn.propose(prof, "hard cuts everywhere except a quick whip into b-roll")
    got = {r["key"].removeprefix("transitions."): r["proposed"]["style"] for r in d["rows"]}
    assert got == {"cut": "none", "broll_in": "whip", "broll_out": "none", "layout": "none", "bumper": "none"}
    row = next(r for r in d["rows"] if r["key"] == "transitions.broll_in")
    assert row["says"] == "Into extra clips: a 0.2 s whip instead of a 0.2 s zoom"
    assert [c["kind"] for c in row["conflicts"]] == ["rule"]
    rows = sn.approved(prof, [{"key": r["key"], "value": r["proposed"], "phrase": r["phrase"]} for r in d["rows"]])
    assert len(rows) == 5
    for text, key, style in (
        ("dissolve between chapters", "transitions.chapter", "dissolve"), ("straight cuts", "transitions.cut", "none"),
        ("soft cuts", "transitions.cut", "dissolve"), ("no dissolves", "transitions.layout", "none"),
    ):  # fmt: skip
        assert {r["key"]: r["proposed"]["style"] for r in sn.propose(prof, text)["rows"]}.get(key) == style, text
